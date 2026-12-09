"""Check the selected camera and evaluated meshes at the instant a visual claim is made."""

from bpy_extras.object_utils import world_to_camera_view
import bpy
from mathutils import Vector


def readable(scene, camera, graph, root, point, visible):
    pixel = world_to_camera_view(scene, camera, point)
    return (
        pixel.z > 0
        and 0.035 < pixel.x < 0.965
        and 0.04 < pixel.y < 0.96
        and visible(scene, graph, camera.matrix_world.translation, point, root)
    )


def check(scene, shot, targets, rigs, visible):
    receipts = []
    for action in shot.get("physical", {}).get("actions", []):
        prop, height = targets[action["subject"]]
        kind = action["kind"]
        for fraction in (0.06, 0.52, 0.94):
            t = action["start"] + fraction * (action["end"] - action["start"])
            frame = 1 + round(t * (scene.frame_end - 1))
            scene.frame_set(frame)
            graph = bpy.context.evaluated_depsgraph_get()
            cam = scene.camera
            p = prop.evaluated_get(graph).matrix_world
            pieces = [
                o
                for o in prop.children_recursive
                if o.type in ("MESH", "FONT") and not o.evaluated_get(graph).hide_render
            ]
            if kind == "vanish" and fraction > 0.55:
                if pieces:
                    raise ValueError(f"{action['subject']} still has visible geometry at frame {frame}.")
                receipts.append((kind, frame, "absent"))
                continue
            if kind == "vanish" and 0.4 <= fraction <= 0.55:
                continue
            if not pieces:
                raise ValueError(f"{action['subject']} has no visible geometry at frame {frame}.")
            point = p.translation + Vector((0, 0, height))
            if kind == "vanish":
                # A hollow/custom mesh can have air at its origin. Require a genuinely
                # visible front surface before the held shot shows it disappear.
                centers = [o.evaluated_get(graph).matrix_world @ (sum((Vector(c) for c in o.bound_box), Vector()) / 8)
                           for o in pieces]
                if not any(readable(scene, cam, graph, prop, v, visible) for v in centers):
                    raise ValueError(f"{action['subject']} has no readable surface before it disappears at frame {frame}.")
            elif kind == "convey":
                material = shot["cargo_sockets"]
                source, dest = action["actor"], action["target"]
                a = targets[source][0].matrix_world @ Vector(material[source])
                b = targets[dest][0].matrix_world @ Vector(material[dest])
                span = b - a
                if span.length < 0.65:
                    raise ValueError("The two loading points overlap in world space.")
                along = (p.translation - a).dot(span) / span.length_squared
                if abs(along - fraction) > 0.18 or not readable(scene, cam, graph, prop, point, visible):
                    raise ValueError(
                        f"The cargo cannot be seen traveling between its supports at frame {frame}."
                    )
                if not all(
                    readable(scene, cam, graph, targets[k][0], x, visible)
                    for k, x in [(source, a), (dest, b)]
                    if (p.translation - x).length > 0.35
                ):
                    raise ValueError("A cargo loading point is cut off or obstructed.")
            elif kind == "display":
                eyes = [o for o in pieces if o.get("display_eye")]
                power = shot.get("screen_power", {}).get(action["subject"], {"start": 0})
                if power is None or frame < 1 + round(power["start"] * (scene.frame_end - 1)):
                    if eyes or not readable(scene, cam, graph, prop, point, visible):
                        raise ValueError("The inactive display must be visible and empty before the call.")
                    receipts.append((kind, frame, "screen blank"))
                    continue
                if len(eyes) != 2:
                    raise ValueError("Display has no identifiable face.")
                pixels = []
                for eye in eyes:
                    point = eye.evaluated_get(graph).matrix_world.translation
                    if not readable(scene, cam, graph, eye.parent, point, visible):
                        raise ValueError(f"Face inside {prop.name} is obscured at frame {frame}.")
                    pixels.append(world_to_camera_view(scene, cam, point).x)
                if abs(pixels[1] - pixels[0]) < 0.055:
                    raise ValueError("The face inside the screen is too small to read.")
            elif kind in ("inscribe", "append"):
                letters = [o for o in pieces if o.type == "FONT" and o.get("inscription") and o.data.body]
                if fraction < 0.4:
                    prior_labels = [o["literal"] for o in letters]
                if kind == "append" and fraction > 0.55:
                    expected = "\n".join([*prior_labels, action["target"]])
                else:
                    expected = action["target"]
                if fraction > 0.55 and not any(o["literal"] == expected for o in letters):
                    raise ValueError("The new inscription is missing from the visible panel.")
                if fraction < 0.4 and not letters:
                    if not readable(scene, cam, graph, prop, point, visible):
                        raise ValueError("The initially blank panel is hidden.")
                    continue
                if not letters or not any(
                    readable(scene, cam, graph, o, o.evaluated_get(graph).matrix_world.translation, visible)
                    for o in letters
                ):
                    raise ValueError(f"Lettering is out of view at frame {frame}.")
            elif kind == "tether":
                destination, _ = targets[action["target"]]
                if not any(
                    readable(
                        scene,
                        cam,
                        graph,
                        destination,
                        o.evaluated_get(graph).matrix_world.translation,
                        visible,
                    )
                    for o in destination.children_recursive
                    if o.type == "MESH" and not o.evaluated_get(graph).hide_render
                ):
                    raise ValueError(f"The destination of the pull is obscured at frame {frame}.")
                feet = rigs[action["actor"]]["root"].evaluated_get(graph).matrix_world.translation.copy()
                if fraction < 0.4:
                    initial_distance = (feet - p.translation).length
                if fraction > 0.7 and (feet - p.translation).length >= initial_distance - 0.10:
                    raise ValueError("The performer does not approach the tow anchor.")
                cable = next(
                    (
                        o
                        for o in scene.objects
                        if o.get("pull_subject") == action["subject"]
                        and o.get("pull_actor") == action["actor"]
                        and not o.hide_render
                    ),
                    None,
                )
                if cable is None or not readable(
                    scene, cam, graph, cable, cable.matrix_world.translation, visible
                ):
                    raise ValueError(f"The pulling line cannot be seen at frame {frame}.")
            else:
                if not readable(scene, cam, graph, prop, point, visible):
                    raise ValueError(f"{action['subject']} is blocked or outside the frame at {frame}.")
                if kind == "handoff" and fraction == 0.52:
                    entry = next(
                        c
                        for c in shot["contacts"]
                        if c["subject"] == action["subject"] and c["start"] == action["start"]
                    )
                    hands = [
                        rigs[entry[who]][entry[hand]].evaluated_get(graph).matrix_world.translation
                        for who, hand in (("actor", "giver_joint"), ("target", "receiver_joint"))
                    ]
                    if any(
                        (wrist - p.translation).length > 0.46 * rigs[action["actor"]]["root"].scale.x
                        for wrist in hands
                    ):
                        raise ValueError(f"The two hands do not meet the parcel at frame {frame}.")
                if kind == "handoff" and fraction in (0.06, 0.94):
                    entry = next(
                        c
                        for c in shot["contacts"]
                        if c["subject"] == action["subject"] and c["start"] == action["start"]
                    )
                    owner, joint = (
                        (entry["actor"], entry["giver_joint"])
                        if fraction < 0.5
                        else (entry["target"], entry["receiver_joint"])
                    )
                    wrist = rigs[owner][joint].evaluated_get(graph).matrix_world.translation
                    if (p.translation - wrist).length > 0.37 * rigs[owner]["root"].scale.x:
                        raise ValueError(f"{action['subject']} misses {owner}'s grasp at frame {frame}.")
            receipts.append((kind, frame, "visible"))
    return receipts
