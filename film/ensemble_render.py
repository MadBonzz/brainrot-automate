"""Blender stage for timed multi-actor blocking, camera cuts and persistent props."""

import hashlib
import json
import math
import sys
from pathlib import Path
import bpy
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, str(Path(__file__).resolve().parents[1]))
import animate as art
from world_art import city, practical, chest_badge, set_inscription
from festival import street_life, practical_motion, contact_accent
from shot_rhythm import performance_sample, camera_width
from storage import copy_file
from math import sin, cos, pi, radians, atan2, acos, hypot


def ease(t):
    t = max(0, min(1, t))
    return t * t * (3 - 2 * t)


def blend(a, b, t):
    return a + (b - a) * t


def progress(t, a, b):
    return ease((t - a) / (b - a))


def phi(v):
    return (v + pi) % (2 * pi) - pi


def position(actor, t):
    a, b = actor["at"], actor["to"]
    u = progress(t, actor["start"], actor["end"])
    return [blend(x, y, u) for x, y in zip(a, b)]


def channel(points, t):
    """Shape-preserving Hermite curves keep velocity through a passing pose and stop at a reversal."""
    if t <= points[0][0]:
        return points[0][1]

    def slope(i):
        if i == 0 or i == len(points) - 1:
            return 0
        a, x = points[i - 1]
        b, y = points[i]
        c, z = points[i + 1]
        left = (y - x) / (b - a)
        right = (z - y) / (c - b)
        return 2 * left * right / (left + right) if left * right > 0 else 0

    for i, ((a, x), (b, y)) in enumerate(zip(points, points[1:])):
        if t <= b:
            v = (t - a) / (b - a)
            v2 = v * v
            return blend(x, y, v2 * (3 - 2 * v)) + (b - a) * v * (1 - v) * (
                (1 - v) * slope(i) - v * slope(i + 1)
            )
    return points[-1][1]


def perform(a, look, asset, recipes, frames, fps, clock, sightline):
    rig = art.actor(asset, 0, 0, "calm")
    chest_badge(rig, look["badge"])
    # Keep the stock eye joints so saved characters can use the same facial performance.
    head = rig["head"]
    glints = {}
    whites = {}
    corners = {}
    for side in (-1, 1):
        eye = rig["eye" + str(side)]
        eye.location.y = -0.385
        eye.scale.x *= 1.20
        eye.scale.z *= 1.37
        whites[side] = art.part(
            (side * 0.165, -0.354, 0.247), (0.188, 0.050, 0.17), "ivory", head, "sphere"
        )
        glints[side] = art.part(
            (side * 0.165 - 0.018, -0.405, 0.274), (0.038, 0.013, 0.038), "ivory", head, "sphere"
        )
        corners[side] = art.part(
            (side * 0.081, -0.367, 0.069), (0.068, 0.022, 0.035), "ink", head, "sphere"
        )

    for side in (-1, 1):
        for piece in rig["knee" + str(side)].children:
            if (
                piece.type == "MESH"
                and abs(piece.scale.y - 0.05) < 0.001
                and abs(piece.scale.z - 0.07) < 0.001
            ):
                piece.location.y -= 0.012
    root = rig["root"]
    root.scale = [look["height"]] * 3
    phase = int(hashlib.sha256(a["id"].encode()).hexdigest()[:4], 16) / 65536 * 2 * pi
    start, end = a["start"], a["end"]
    beat_seconds = (frames - 1) / fps
    notice = [t * beat_seconds + 0.06 + phase * 0.018 for t in a.get("notice", [])]
    dx, dy = [v - u for u, v in zip(a["at"], a["to"])]
    dist = hypot(dx, dy)
    size = look["height"]
    paths = {
        (j, k) for cue in a["cues"] for j, chs in recipes[cue["action"]]["channels"].items() for k in chs
    }
    default = {k: tuple(rig[k].scale) for k in ("eye1", "eye-1", "mouth")}
    mood = a["mood"]
    # Curves sample the performed pose in seconds. Blender interpolates between knots at render cadence.
    keys = (1,) if a.get("pose") == "frozen" else sorted({1, frames, *range(1, frames + 1, 2)})
    for frame in keys:
        t = (frame - 1) / max(frames - 1, 1)
        sec = clock + (frame - 1) / fps
        u = progress(t, start, end)
        travel = dist * u / size
        angle = blend(
            radians(a["facing"]),
            radians(a["facing"]) + phi(radians(a["end_facing"] - a["facing"])),
            ease(t),
        )
        moving = 0
        if dist > 0.015 and not a.get("carried_motion"):
            span = max(0.01, (end - start) * 0.17)
            moving = progress(t, start - span, start + span) * (1 - progress(t, end - span, end + span))
            angle += phi(atan2(dx, -dy) - angle) * moving
        x, y = position(a, t)
        root.location = (x, y, blend(*a.get("lift", (0, 0)), u))
        if "pitch" in a:
            root.rotation_euler.x = radians(blend(*a["pitch"], u))
            root.keyframe_insert(data_path="rotation_euler", index=0, frame=frame)
        root.rotation_euler.z = angle
        root.keyframe_insert(data_path="location", frame=frame)
        root.keyframe_insert(data_path="rotation_euler", frame=frame, index=2)
        vals = dict.fromkeys(paths, 0.0)

        def add(j, k, v):
            vals[j, k] = vals.get((j, k), 0) + v

        support = a.get("support", {})
        def posture(kind):
            return blend(float(support.get("from_pose") == kind), float(support.get("to_pose") == kind), u)
        if support.get("prop"):
            crouched = posture("under")
            seated = posture("seated")
            add("head", "delta_rotation_euler.x", -radians(73) * crouched)
            add("spine", "delta_rotation_euler.x", -radians(6) * crouched)
            for side in (-1, 1):
                add("leg"+str(side), "delta_rotation_euler.x", -radians(82)*seated)
                add("knee"+str(side), "delta_rotation_euler.x", radians(88)*seated)
        add("spine", "delta_rotation_euler.y", 0.025 * sin(sec * 2.2 + phase))
        target = sightline(t)
        if target is not None:
            direction = atan2(target[0] - x, y - target[1])
            yaw = max(-0.67, min(0.67, phi(direction - angle)))
            add("head", "delta_rotation_euler.z", yaw * (0.72 + 0.12 * sin(sec * 1.28 + phase)))
            if len(target) > 2:
                add("head", "delta_rotation_euler.x", max(-0.27, min(0.32, (2 * size - target[2]) * 0.19)))
        add("head", "delta_rotation_euler.z", 0.047 * sin(sec * 1.95 + phase))
        add(
            "head",
            "delta_rotation_euler.x",
            (0.075 if mood == "worried" else -0.04) + 0.027 * sin(sec * 2.6 + phase),
        )
        # A moving object draws the eyes, then the head, then the shoulders; reactions ripple through a group.
        elapsed = (frame - 1) / fps

        def pulse(delay):
            return max(
                (
                    sin(pi * (elapsed - hit - delay) / 0.54) ** 2
                    for hit in notice
                    if 0 < elapsed - hit - delay < 0.54
                ),
                default=0,
            )

        add("head", "delta_rotation_euler.x", -0.115 * pulse(0))
        add("spine", "delta_rotation_euler.x", -0.065 * pulse(0.10))
        add("spine", "delta_location.z", 0.014 * sin(sec * 2.7 + phase) + 0.024 * pulse(0.08))
        for side in (-1, 1):
            add(
                "arm" + str(side),
                "delta_rotation_euler.y",
                -side * 0.074,
            )
            add(
                "elbow" + str(side), "delta_rotation_euler.x", -0.12
            )
            # In stance the sole stays at the planted longitudinal coordinate. During swing it lifts and passes.
            stride = 1.12
            cycle = (travel / stride + 0.25 + (side == 1) * 0.5) % 1
            if cycle < 0.5:
                forward = stride * (0.25 - cycle)
                lift = 0
            else:
                v = (cycle - 0.5) * 2
                forward = stride * (-0.25 + 0.5 * ease(v))
                lift = 0.17 * sin(pi * v)
            reach = math.hypot(forward, 0.79 - lift)
            bend = acos(min(1, reach / 0.88))
            thigh = -(atan2(forward, 0.79 - lift) + bend)
            add("leg" + str(side), "delta_rotation_euler.x", moving * thigh)
            add("knee" + str(side), "delta_rotation_euler.x", moving * 2 * bend)
            add("arm" + str(side), "delta_rotation_euler.x", moving * 0.53 * cos(2 * pi * cycle))
        add("root", "delta_location.z", moving * (-0.075 + 0.025 * cos(travel / 1.12 * 4 * pi)))
        for c in a["cues"]:
            r = recipes[c["action"]]
            local, weight = performance_sample(
                (t - c["start"]) * beat_seconds,
                (c["end"] - c["start"]) * beat_seconds,
                r,
                c.get("play", "accent"),
            )
            if weight == 0:
                continue
            for j, chs in r["channels"].items():
                for k, pts in chs.items():
                    add(j, k, weight * channel(pts, local))
        for (j, k), v in vals.items():
            attr, axis = k.split(".")
            idx = "xyz".index(axis)
            o = rig[j]
            getattr(o, attr)[idx] = v
            o.keyframe_insert(data_path=attr, index=idx, frame=frame)
        blink = max(0.09, 1 - max(0, 1 - abs((sec + phase) % 3.25 - 1.5) / 0.12))
        for side in (-1, 1):
            k = "eye" + str(side)
            eye = rig[k]
            eye.scale.z = default[k][2] * blink * (1.32 if mood == "surprised" else 1)
            eye.keyframe_insert(data_path="scale", index=2, frame=frame)
            eyeshift = max(-0.020, min(0.020, vals.get(("head", "delta_rotation_euler.z"), 0) * 0.034))
            eye.delta_location.x = eyeshift
            eye.keyframe_insert(data_path="delta_location", index=0, frame=frame)
            whites[side].scale.z = 0.17 * blink
            whites[side].keyframe_insert(data_path="scale", index=2, frame=frame)
            glints[side].scale.z = 0.038 * blink
            glints[side].delta_location.x = eyeshift
            glints[side].keyframe_insert(data_path="scale", index=2, frame=frame)
            glints[side].keyframe_insert(data_path="delta_location", index=0, frame=frame)
            smile = {"proud": 0.034, "calm": 0.016, "surprised": -0.020, "worried": -0.028}[mood]
            corners[side].location = (
                side * (0.057 if mood == "surprised" else 0.090),
                -0.365,
                0.064 + smile,
            )
            corners[side].rotation_euler.y = -side * smile * 18
            brow = rig["brow" + str(side)]
            brow.rotation_euler.y = side * (
                {"worried": 0.39, "surprised": -0.24, "proud": -0.23, "calm": -0.1}[mood]
                + 0.06 * sin(sec * 2 + phase + side)
            )
            brow.delta_location.z = (0.047 if mood == "surprised" else 0.018) * sin(sec * 2.5 + phase)
            brow.keyframe_insert(data_path="rotation_euler", index=1, frame=frame)
            brow.keyframe_insert(data_path="delta_location", index=2, frame=frame)
        mouth = rig["mouth"]
        mouth.scale.z = (
            default["mouth"][2] * ({"surprised": 3, "worried": 1.7, "proud": 1.7, "calm": 1}[mood])
        )
        # Only the on-screen actor assigned a line articulates the voiced passage.
        syllable = max((max(0, 1 - abs(t - mid) / half) for mid, half in a.get("syllables", [])), default=0)
        mouth.scale.z *= 1.45 + 2.1 * syllable + 0.15 * sin(sec * 4.3 + phase)
        mouth.keyframe_insert(data_path="scale", index=2, frame=frame)
        mouth.scale.x = default["mouth"][0] * (
            0.69 if mood == "surprised" else 1.22 if mood == "proud" else 1
        )
    return rig


def carry_passengers(scene, spec, rigs):
    for mount in spec["shot"].get("mounts", []):
        carrier = mount["prop"]
        base = spec["before"][carrier]
        events = [e for e in spec["shot"]["events"] if e["id"] == carrier]
        root = rigs[mount["actor"]]["root"]
        for frame in range(1, scene.frame_end + 1):
            t = (frame - 1) / max(1, scene.frame_end - 1)
            a, b, u = base, base, 0
            for event in events:
                if t < event["start"]:
                    break
                b = event
                u = progress(t, event["start"], event["end"])
                if u < 1:
                    break
                a = event
            loc = Vector(a["to"]).lerp(Vector(b["to"]), u)
            yaw = radians(a["spin"]) + phi(radians(b["spin"] - a["spin"])) * u
            x, y, z = mount["offset"]
            root.location = loc + Vector((x * cos(yaw) - y * sin(yaw), x * sin(yaw) + y * cos(yaw), z))
            root.keyframe_insert(data_path="location", frame=frame)


def place_props(spec, props, rigs, frames, assets):
    targets = {}
    for p in props:
        name = p["id"]
        old = spec["before"][name]
        if p["kind"] == "elevator":
            p = dict(p,directory=bool(p["text"]) or any(e["id"]==name and e["text"] for e in spec["shot"]["events"]) or bool(old["text"]))
        root, letters, center = practical(dict(p,clock=spec.get("stage_clock",spec["clock"])))
        if p.get("depicts"):
            image_rig = art.actor(assets[p["depicts"]]["path"], 0, 0, "calm")
            for side in (-1, 1):
                image_rig[f"eye{side}"]["display_eye"] = True
            portrait = image_rig["root"]
            for piece in portrait.children_recursive:
                piece["display_image"] = True
            portrait.parent = root
            portrait.scale = (0.78, 0.035, 0.78)
            portrait.location = (0, -0.13, -0.55)
            # The miniature is a waist-up image entirely inside the lit panel.
            for side in (-1, 1):
                for piece in image_rig[f"leg{side}"].children_recursive:
                    piece["screen_crop"] = True
                    piece.hide_render = True
        for piece in root.children:
            if "oscillator" in piece and old["text"] != "STILL":
                axis, amplitude, phase, rate = piece["oscillator"]
                axis = int(axis)
                path = "delta_location" if axis < 3 else "delta_rotation_euler"
                for f in sorted({1, frames, *range(1, frames + 1, 3)}):
                    getattr(piece, path)[axis % 3] = amplitude * sin(
                        (spec.get("stage_clock", spec["clock"]) + (f - 1) / art.FPS) * rate + phase
                    )
                    piece.keyframe_insert(data_path=path, index=axis % 3, frame=f)
        events = [e for e in spec["shot"]["events"] if e["id"] == name]
        practical_motion(root, old, events, spec.get("stage_clock", spec["clock"]), frames, art.FPS)
        scene = bpy.context.scene
        states = [(1, old["text"])]

        def world_pose(state, graph):
            offset = Vector(state["to"])
            angle = radians(state["spin"])
            if not state["anchor"]:
                return offset, angle, False
            owner, joint = state["anchor"].split("@")
            if owner not in rigs:
                return offset, angle, True
            matrix = rigs[owner][joint].evaluated_get(graph).matrix_world
            if p["kind"] == "paper" and joint.startswith("wrist"):
                # The cuff pivot is inside the hand. Put the sheet in front of the fingers.
                offset.y = min(offset.y, -0.24 - 0.03 * p["scale"])
            return matrix @ offset, angle + matrix.to_euler().z, False

        def leaves(state, frame):
            for o in root.children:
                if o.get("paint_gap"):
                    o.delta_location.z = -0.28 if state["text"] == "GAP" else 0
                    o.keyframe_insert(data_path="delta_location", index=2, frame=frame)
                if o.get("door_hinge"):
                    o.rotation_euler.z = radians(88) if state["text"] == "OPEN" else 0
                    o.keyframe_insert(data_path="rotation_euler",index=2,frame=frame)
                if "hatch_leaf" in o:
                    o.delta_location.x = o["hatch_leaf"] * (0.68 if state["text"] == "OPEN" else 0)
                    o.keyframe_insert(data_path="delta_location", index=0, frame=frame)

        leaves(old, 1)
        keyed = {1, frames}
        for e in events:
            f = 1 + round(e["start"] * (frames - 1))
            g = max(f + 1, 1 + round(e["end"] * (frames - 1)))
            keyed.update((f, g))
            if e["text"] != states[-1][1]:
                states.append((g, e["text"]))
            leaves(old, f)
            leaves(e, g)
            old = e
        previous = spec["before"][name]
        if events or previous["anchor"]:
            keyed.update(range(1, frames + 1, 2))
        last_angle = None
        visibility = {}
        last_hidden = None
        last_screen = None
        power = spec["shot"].get("screen_power", {}).get(name, {"start": 0})
        on = 1 + round(power["start"] * (frames - 1)) if power else frames + 1
        if 1 <= on <= frames:
            keyed.add(on)
        for f in sorted(keyed):
            t = (f - 1) / max(1, frames - 1)
            scene.frame_set(f)
            graph = bpy.context.evaluated_depsgraph_get()
            source = previous
            dest = previous
            fraction = 1
            for e in events:
                if t < e["start"]:
                    break
                dest = e
                fraction = progress(t, e["start"], e["end"])
                if t <= e["end"]:
                    break
                source = e
            a, ang, hidden = world_pose(source, graph)
            b, target, hidden2 = world_pose(dest, graph)
            root.location = a.lerp(b, fraction)
            yaw = ang + phi(target - ang) * fraction
            if last_angle is not None:
                yaw = last_angle + phi(yaw - last_angle)
            root.rotation_euler.z = yaw
            last_angle = yaw
            root.keyframe_insert(data_path="location", frame=f)
            root.keyframe_insert(data_path="rotation_euler", index=2, frame=f)
            active = source if fraction < 0.5 else dest
            invisible = (hidden if fraction < .5 else hidden2) or active.get("absent",False)
            screen_on = f >= on
            if f == 1 or invisible != last_hidden or screen_on != last_screen:
                visibility[f] = invisible
                for o in root.children_recursive:
                    o.hide_render = invisible or bool(o.get("screen_crop")) or bool(o.get("display_image") and not screen_on)
                    o.keyframe_insert(data_path="hide_render", frame=f)
            last_hidden = invisible
            last_screen = screen_on
        if letters:
            # Font body cannot be animated. Switch the visibility of coincident text objects on the change frame.
            for i, (f, body) in enumerate(states):
                o = letters.copy()
                o.data = letters.data.copy()
                bpy.context.collection.objects.link(o)
                set_inscription(o, body)
                o["inscription"] = True
                if letters.animation_data:
                    o.animation_data_clear()
                end = states[i + 1][0] if i + 1 < len(states) else frames + 1
                hidden = False
                for frame in sorted({0, f, end, *visibility}):
                    hidden = visibility.get(frame, hidden)
                    o.hide_render = hidden or not f <= frame < end
                    o.keyframe_insert(data_path="hide_render", frame=frame)
            bpy.data.objects.remove(letters, do_unlink=True)
        if p["kind"] == "serpent":
            interest = art.empty("Serpent head", (-0.72, -0.08, 0.83), root)
            interest["camera_interest"] = True
            targets[name] = (interest, 0)
        else:
            targets[name] = (root, center)
    return targets


def move_cargo(scene, shot, props, targets, rigs):
    from film.cargo import socket

    by_id = {p["id"]: p for p in props}
    routes = shot.get("cargo_routes", {})
    previous = shot.get("initial_cargo", {})
    from graphlib import TopologicalSorter

    shipments = previous.keys() | routes.keys()
    supports = {
        k: ({previous[k]} if k in previous else set())
        | {a[side] for a in routes.get(k, []) for side in ("actor", "target")}
        for k in sorted(shipments)
    }
    for item in TopologicalSorter(supports).static_order():
        if item not in shipments:
            continue
        route = routes.get(item, [])
        # A separately authored pick-up or exit supersedes a support in subsequent shots.
        release = next((e for e in shot["events"] if e["id"] == item), None)
        if route and release:
            raise ValueError("Give cargo and its subsequent pickup separate action intervals.")
        root = targets[item][0]

        def point(key):
            return targets[key][0].matrix_world @ Vector(socket(by_id[key]))

        for frame in range(1, scene.frame_end + 1):
            t = (frame - 1) / max(1, scene.frame_end - 1)
            if release and t >= release["end"]:
                break
            scene.frame_set(frame)
            sender = previous.get(item) or route[0]["actor"]
            pos = point(sender)
            for action in route:
                if t < action["start"]:
                    break
                u = progress(t, action["start"], action["end"])
                pos = point(action["actor"]).lerp(point(action["target"]), u)
                if t < action["end"]:
                    break
            if release and t >= release["start"]:
                end = Vector(release["to"])
                if release["anchor"]:
                    who, joint = release["anchor"].split("@")
                    end = rigs[who][joint].matrix_world @ end
                pos = pos.lerp(end, progress(t, release["start"], release["end"]))
            root.location = pos
            root.keyframe_insert(data_path="location", frame=frame)


CAMERA_OFFSETS = (
    (0, 0),
    (-15, 2),
    (15, 2),
    (-30, 5),
    (30, 5),
    (0, 16),
    (-48, 9),
    (48, 9),
    (-63, 8),
    (63, 8),
)


def camera_pose(camera, targets, rigs, looks, graph, v, yaw, pitch):
    focus = camera["focus"]
    locs = []
    close_face = len(focus) == 1 and focus[0] in rigs and camera["size"] <= 2.3
    for name in focus:
        if name in rigs:
            rig = rigs[name]
            # World Z above the feet points into empty space when a performer lies down,
            # ducks or leans out. Follow the actual animated face and sternum instead.
            head = rig["head"].evaluated_get(graph).matrix_world @ Vector((0, -0.22, 0.22))
            chest = rig["spine"].evaluated_get(graph).matrix_world @ Vector((0, -0.09, 0.33))
            locs.append(head if close_face else chest.lerp(head, 0.45))
        else:
            root, height = targets[name]
            world = root.evaluated_get(graph).matrix_world
            if len(focus) == 1 and camera["size"] <= 2.4 and root.get("closeup_interest") is not None:
                locs.append(world @ Vector(root["closeup_interest"]))
            else:
                locs.append(world.translation + Vector((0, 0, height)))
    grasp = camera.get("detail", {}).get("wrists", [])
    if grasp:
        locs = [locs[0]]
        for endpoint in grasp:
            actor, joint = endpoint.split("@")
            locs.append(rigs[actor][joint].evaluated_get(graph).matrix_world.translation.copy())
    if camera.get("detail", {}).get("kind") in ("panel", "print"):
        obj = targets[focus[0]][0]
        panel = obj.evaluated_get(graph).matrix_world
        aim = panel @ Vector(obj.get("print_center", (0, -0.13, 0.79)))
        normal = camera.get("print_normal") or panel.to_quaternion() @ Vector((0, -1, 0))
        return aim + normal * camera["size"] * camera.get("panel_lens", 17) / 36, aim
    aim = sum(locs, Vector()) / len(locs)
    move = camera.get("move", "arc" if camera["drift"] else "follow")
    angle = radians(camera["angle"] + yaw + (camera["drift"] * (ease(v) - 0.5) if move == "arc" else 0))
    el = radians(camera["elevation"] + pitch)
    width = camera_width(camera["size"], v, move)
    right = Vector((cos(angle), sin(angle), 0))
    forward = Vector((sin(angle) * cos(el), -cos(angle) * cos(el), sin(el)))
    if len(locs) > 1:
        # A target closer to a perspective lens has a smaller usable field of view.
        width = max(
            [width]
            + [
                2 * abs((loc - aim).dot(right)) + 1.24 + max(0, (loc - aim).dot(forward)) * 36 / 34
                for loc in locs
            ]
        )
    else:
        width = max(width, targets[focus[0]][0].get("readable_width", 0))
    return aim + forward * width * 34 / 36, aim


def visible(scene, graph, origin, point, owner):
    ray = point - origin
    if ray.length < 0.001:
        return False
    direction = ray.normalized()
    for _ in range(32):
        hit, loc, _, _, obj, _ = scene.ray_cast(
            graph, origin, direction, distance=(point - origin).length + 0.018
        )
        if not hit:
            return True
        if obj.evaluated_get(graph).hide_render:
            origin = loc + direction * 0.003
            if (point - origin).dot(direction) <= 0:
                return True
            continue
        node = obj.original
        while node and node != owner:
            node = node.parent
        return node is not None or (loc - point).length < 0.028
    return False


def panel_lens(scene, camera, f, end, targets, rigs, looks):
    obj = targets[camera["focus"][0]][0]
    samples = sorted({f, (f + end) // 2, end})
    if "print_normal" in camera:
        x, y, z = obj["print_center"]
        w, h = obj["print_extent"]
        points = [Vector((x + dx, y, z + dz)) for dx in (-w, 0, w) for dz in (-h, 0, h)]
    else:
        points = [Vector((x, -0.085, z)) for x in (-0.84, 0, 0.84) for z in (0.15, 0.82, 1.45)]
    for lens in (34, 24, 17, 12, 8, 5):
        clear = True
        for frame in samples:
            scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            mat = obj.evaluated_get(graph).matrix_world
            origin, _ = camera_pose(dict(camera, panel_lens=lens), targets, rigs, looks, graph, 0, 0, 0)
            if not all(visible(scene, graph, origin, mat @ point, obj) for point in points):
                clear = False
                break
        if clear:
            return lens
    raise ValueError(f"The display {obj.name} is physically obstructed. Change its mount or clear the panel.")


def camera_clearance(scene, camera, f, end, targets, rigs, looks):
    detail = camera.get("detail", {}).get("kind")
    if detail in ("panel", "print"):
        return 0, 0
    options = CAMERA_OFFSETS[:3] if detail == "grasp" else CAMERA_OFFSETS
    if detail == "tether":
        options = (*options, (-82, 0), (82, 0), (-105, 8), (105, 8), (0, -12), (33, -10), (-33, -10))
    if detail == "vanish":
        options = (*options, (-86, 18), (86, 18), (-130, 24), (130, 24), (0, 44))
    scores = [0.025 * abs(yaw) + 0.03 * abs(pitch) for yaw, pitch in options]
    ticks = {round(f + (end - f) * k / 6) for k in range(7)}
    if detail == "tether":
        ticks.update(round(f + (end - f) * u) for u in (0.06, 0.52, 0.94))
    for frame in sorted(ticks):
        scene.frame_set(frame)
        graph = bpy.context.evaluated_depsgraph_get()
        evidence = []
        if detail == "tether":
            cable = next(
                o
                for o in scene.objects
                if o.get("pull_subject") == camera["detail"]["subject"]
                and o.get("pull_actor") == camera["detail"]["actor"]
            )
            if not cable.hide_render:
                matrix = cable.evaluated_get(graph).matrix_world
                for portion in (-0.25, 0, 0.25):
                    evidence.extend([(matrix @ Vector((0, 0, portion)), cable)] * 4)
        for key in camera["focus"]:
            obj, height = targets[key]
            if key in rigs and camera.get("detail", {}).get("wrists"):
                for endpoint in camera["detail"]["wrists"]:
                    actor, joint = endpoint.split("@")
                    if key == actor:
                        wrist = rigs[actor][joint]
                        evidence.append((wrist.evaluated_get(graph).matrix_world.translation.copy(), wrist))
            elif key in rigs:
                for side in (-1, 1):
                    eye = rigs[key]["eye" + str(side)]
                    evidence.append(
                        (eye.evaluated_get(graph).matrix_world.translation.copy(), rigs[key]["head"])
                    )
            else:
                landmarks = [o for o in obj.children_recursive if o.get("display_eye")]
                if landmarks:
                    matrix = obj.evaluated_get(graph).matrix_world
                    evidence.extend(
                        (matrix @ Vector((x, -0.08, z)), obj) for x in (-0.78, 0.78) for z in (0.2, 1.37)
                    )
                    evidence.extend(
                        (eye.evaluated_get(graph).matrix_world.translation.copy(), eye) for eye in landmarks
                    )
                else:
                    world = obj.evaluated_get(graph).matrix_world
                    if len(camera["focus"]) == 1 and camera["size"] <= 2.4 and obj.get("closeup_interest") is not None:
                        middle = world @ Vector(obj["closeup_interest"])
                    else:
                        middle = world.translation + Vector((0, 0, height))
                    evidence.extend(
                        (middle + Vector((0, 0, h)), obj.parent if obj.get("camera_interest") else obj)
                        for h in (-0.045, 0.045)
                    )
        v = (frame - f) / max(1, end - f)
        for i, (yaw, pitch) in enumerate(options):
            origin, _ = camera_pose(camera, targets, rigs, looks, graph, v, yaw, pitch)
            scores[i] += sum(not visible(scene, graph, origin, point, root) for point, root in evidence)
    return options[min(range(len(scores)),key=scores.__getitem__)]


def shoot(spec, plan):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    art.mesh_cache.clear()
    scene = bpy.context.scene
    shot = spec["shot"]
    frames = spec["frames"]
    fps = plan["fps"]
    art.job = plan
    art.FPS = fps
    art.setup()
    scene.view_settings.exposure = 0.60
    sh = scene.display.shading
    sh.studio_light = "paint.sl"
    sh.show_shadows = True
    sh.shadow_intensity = 0.12
    sh.studiolight_rotate_z = 0.1
    sh.show_specular_highlight = True
    sh.cavity_ridge_factor = 0.72
    sh.cavity_valley_factor = 0.82
    scene.display.light_direction = (0.46, 0.39, 0.8)
    sh.background_color = art.rgb("B7D0D2")[:3]
    scene.world.color = sh.background_color
    place = plan["places"][shot["place"]]
    light = place.get("light", "daylight")
    if light != "daylight":
        sh.studio_light = "outdoor.sl" if light == "late_sun" else "studio.sl"
        scene.view_settings.exposure = 0.48 if light == "late_sun" else 0.55
        sh.studiolight_rotate_z = 1.5 if light == "late_sun" else -0.85
    city(place)
    if not shot.get("physical", {}).get("boundaries"):
        street_life(place, spec.get("stage_clock", spec["clock"]), frames, fps)
    for poly in art.mesh("sphere").polygons:
        poly.use_smooth = True
    rigs = {}
    targets = {}
    actors = {a["id"]: a for a in shot["actors"]}

    def target_position(focus, t):
        if focus in actors:
            target = actors[focus]
            elevation = blend(*target.get("lift", (0, 0)), progress(t, target["start"], target["end"]))
            return [*position(target, t), elevation + 2 * plan["looks"][focus]["height"]]
        if focus not in spec["before"]:
            return None

        def landmark(state):
            owner = state["anchor"].partition("@")[0]
            if owner in actors:
                return [*position(actors[owner], t), 1.5 * plan["looks"][owner]["height"]]
            return [*state["to"][:2], state["to"][2] + 0.6]

        xyz = landmark(spec["before"][focus])
        for event in shot["events"]:
            if event["id"] == focus and event["start"] <= t:
                u = progress(t, event["start"], event["end"])
                xyz = [blend(x, y, u) for x, y in zip(xyz, landmark(event))]
        return xyz

    def sightline(actor, t):
        target = target_position(actor["look_at"], t)
        for glance in actor.get("gaze", []):
            if t < glance["at"]:
                break
            next_target = target_position(glance["focus"], t)
            if next_target is None:
                continue
            if target is None:
                target = next_target
                continue
            turn = ease((t - glance["at"]) * (frames - 1) / (fps * 0.24))
            target = [blend(x, y, turn) for x, y in zip(target, next_target)]
        return target

    for a in shot["actors"]:
        i = a["id"]
        look = plan["looks"][i]
        noticed = [e["end"] for e in shot["events"] if e["id"] == a["look_at"]] + [
            g["at"] for g in a.get("gaze", [])
        ]
        rigs[i] = perform(
            dict(a, notice=noticed, carried_motion=any(link["actor"] == i for link in shot.get("links", []))),
            look,
            plan["assets"][i]["path"],
            plan["motions"],
            frames,
            fps,
            spec.get("stage_clock", spec["clock"]),
            lambda t: sightline(a, t),
        )
        targets[i] = (rigs[i]["root"], 1.57 * look["height"])
    from rig_contacts import clear_walkways, protect_hands, pose_transfers

    scene.frame_end = frames
    carry_passengers(scene, spec, rigs)
    if shot.get("mounts"):
        from film.staging import check_marks

        local_props = {p["id"]: p for p in plan["props"]}
        for frame in range(1, frames + 1):
            scene.frame_set(frame)
            marks = [
                (name, *rig["root"].matrix_world.translation, plan["looks"][name]["height"])
                for name, rig in rigs.items()
            ]
            check_marks(marks, shot["physical"]["boundaries"], local_props, (frame - 1) / max(1, frames - 1))
    if "physical" not in shot:
        clear_walkways(scene, {k: (r["root"], plan["looks"][k]["height"]) for k, r in rigs.items()})
    pose_transfers(scene, shot.get("contacts", []), rigs)
    protect_hands(scene, rigs)
    props = [dict(p, wall_color=place["wall"]) for p in plan["props"] if p["place"] == shot["place"]]
    targets.update(place_props(spec, props, rigs, frames, plan["assets"]))
    move_cargo(scene,shot,props,targets,rigs)
    for link in shot.get("links", []):
        cable = art.part((0, 0, 0), (0.04, 0.04, 1), "E4E9EF", shape="cylinder")
        cable["pull_subject"] = link["subject"]
        cable["pull_actor"] = link["actor"]
        scene.frame_set(1)
        rider = rigs[link["actor"]]
        anchor = targets[link["subject"]][0]
        local_anchor = rider["root"].matrix_world.inverted() @ anchor.matrix_world.translation
        side = 1 if local_anchor.x >= 0 else -1
        harness = art.part((side * 0.55, -0.12, 0.73), (0.13, 0.23, 0.14), "535E70", rider["spine"])
        for frame in range(1, frames + 1):
            scene.frame_set(frame)
            t = (frame - 1) / max(1, frames - 1)
            a = harness.matrix_world @ Vector((side * 0.51, -0.2, 0.25))
            obj, height = targets[link["subject"]]
            b = obj.matrix_world.translation + Vector((0, 0, height))
            cable.location = (a + b) / 2
            cable.scale.z = max(0.001, (b - a).length)
            cable.rotation_euler = (b - a).to_track_quat("Z", "Y").to_euler()
            cable.hide_render = not link["start"] <= t <= link["end"]
            for path in ("location", "rotation_euler", "scale", "hide_render"):
                cable.keyframe_insert(data_path=path,frame=frame)
    for name, fraction in shot.get("hidden_after", {}).items():
        cut = max(2, 1 + round(fraction * (frames - 1)))
        for child in rigs[name]["root"].children_recursive:
            if child.type not in ("MESH", "FONT") or child.hide_render:
                continue
            child.hide_render = False
            child.keyframe_insert(data_path="hide_render", frame=1)
            child.hide_render = True
            child.keyframe_insert(data_path="hide_render", frame=cut)
    for accent in shot.get("accents", []):
        frame = 1 + round(accent["at"] * (frames - 1))
        obj, height = targets[accent["focus"]]
        scene.frame_set(frame)
        origin = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world.translation.copy()
        origin.z += height
        contact_accent(accent["kind"], origin, frame, fps, frames)
    scene.frame_start = 1
    scene.frame_end = frames
    for idx, c in enumerate(shot["cameras"]):
        f = 1 + round(c["start"] * (frames - 1))
        end = (
            1 + round(shot["cameras"][idx + 1]["start"] * (frames - 1)) - 1
            if idx + 1 < len(shot["cameras"])
            else frames
        )
        lens = bpy.data.cameras.new("Lens")
        cam = bpy.data.objects.new("Camera", lens)
        scene.collection.objects.link(cam)
        marker = scene.timeline_markers.new("Cut", frame=f)
        marker.camera = cam
        if idx == 0:
            scene.camera = cam
        lens.type = "PERSP"
        lens.sensor_fit = "HORIZONTAL"
        # A close view of a printed prop must frame its face, even when the owner
        # is also named. Hold the viewing direction through a turn to show the reveal.
        printed = [k for k in c["focus"] if "print_center" in targets[k][0]]
        if len(printed) == 1 and len(c["focus"]) <= 2 and c["size"] <= 3.2 and not c.get("detail"):
            key = printed[0]
            root = targets[key][0]
            scene.frame_set(end)
            graph = bpy.context.evaluated_depsgraph_get()
            front = root.evaluated_get(graph).matrix_world.to_quaternion() @ Vector((0, -1, 0))
            angle = radians(c["angle"])
            if front.dot(Vector((sin(angle), -cos(angle), 0))) > 0.35 and any(
                o.get("inscription") and o.data.body and not o.evaluated_get(graph).hide_render
                for o in root.children
            ):
                c = dict(c, focus=[key], size=root["readable_width"], print_normal=front,
                         detail={"kind": "print"}, move="follow")
        if c.get("detail", {}).get("kind") in ("panel", "print"):
            c = dict(c, panel_lens=panel_lens(scene, c, f, end, targets, rigs, plan["looks"]))
            lens.clip_start = 0.012
        lens.lens = c.get("panel_lens",34)
        if (
            len(c["focus"]) == 1
            and c["focus"][0] in rigs
            and c["size"] <= 2.5
            and place.get("finish") == "textured"
        ):
            # Choose the face side once per cut. A follow shot should never orbit mid-line.
            scene.frame_set((f + end) // 2)
            rig = rigs[c["focus"][0]]
            face = rig["head"].evaluated_get(bpy.context.evaluated_depsgraph_get()).matrix_world
            forward = face.to_quaternion() @ Vector((0, -1, 0))
            heading = atan2(forward.x, -forward.y)
            offset = max(-0.68, min(0.68, phi(radians(c["angle"]) - heading)))
            c = dict(c, angle=math.degrees(heading + offset))
        yaw_offset, pitch_offset = camera_clearance(scene, c, f, end, targets, rigs, plan["looks"])
        move = c.get("move", "arc" if c["drift"] else "follow")
        samples = [f] if move == "hold" else sorted({f, end, *range(f, end + 1, 3)})
        for k in samples:
            scene.frame_set(k)
            graph = bpy.context.evaluated_depsgraph_get()
            cam.location, aim = camera_pose(
                c, targets, rigs, plan["looks"], graph, (k - f) / max(1, end - f), yaw_offset, pitch_offset
            )
            cam.rotation_euler = (aim - cam.location).to_track_quat("-Z", "Y").to_euler()
            cam.keyframe_insert(data_path="location", frame=k)
            cam.keyframe_insert(data_path="rotation_euler", frame=k)
    if shot.get("selective_color"):
        keep = set()
        for name in shot["selective_color"]:
            root = targets[name][0]
            if root.get("camera_interest"):
                root = root.parent
            keep.update(root.children_recursive)
            keep.add(root)
        for obj in scene.objects:
            if obj.type in ("MESH", "FONT") and obj not in keep:
                y = sum(a * b for a, b in zip(obj.color, (0.2126, 0.7152, 0.0722)))
                obj.color = (y, y, y, 1)
    if place.get("finish") == "textured":
        from surface_art import finish

        finish(scene)
        scene.view_settings.exposure -= 0.15
        sh.shadow_intensity = 0.31
    if "atmosphere" in shot:
        from atmosphere import stage

        stage(scene, shot["atmosphere"], frames, fps, spec.get("stage_clock", spec["clock"]))
    from frame_evidence import check

    scene["verified_actions"] = json.dumps(check(scene,shot,targets,rigs,visible))
    scene.frame_set(1)
    return scene


def run(plan):
    for s in plan["shots"]:
        clip = Path(s["clip"])
        if clip.is_file():
            continue
        scene = shoot(s, plan)
        clip.parent.mkdir(parents=True, exist_ok=True)
        if plan.get("plates"):
            for f in s["sample_frames"]:
                scene.frame_set(f)
                scene.render.image_settings.file_format = "PNG"
                scene.render.filepath = str(clip.parent / f"{clip.stem}-{f}.png")
                bpy.ops.render.render(write_still=True)
            continue
        import tempfile

        with tempfile.TemporaryDirectory(dir=clip.parent) as tmp:
            target = Path(tmp) / "clip.mp4"
            scene.render.image_settings.file_format = "FFMPEG"
            scene.render.ffmpeg.format = "MPEG4"
            scene.render.ffmpeg.codec = "H264"
            scene.render.ffmpeg.constant_rate_factor = "HIGH"
            scene.render.ffmpeg.ffmpeg_preset = "REALTIME"
            scene.render.filepath = str(target)
            bpy.ops.render.render(animation=True)
            target.replace(clip)
        copy_file(clip, s["shared"])


if __name__ == "__main__":
    run(json.loads(Path(sys.argv[-1]).read_text(encoding="utf8")))
