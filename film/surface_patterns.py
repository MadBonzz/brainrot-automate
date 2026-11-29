"""Repeated surface features authored once in the local coordinates of a reusable prop."""

from math import asin, atan2, ceil, cos, degrees, pi, radians, sin, sqrt


def validate(prop, pattern):
    number = pattern["part"]
    if type(number) is not int or not 1 <= number <= len(prop["parts"]):
        raise ValueError("Surface patterns need an existing one-based part number.")
    if prop["parts"][number - 1]["shape"] not in ("sphere", "box"):
        raise ValueError("A repeated surface needs a solid curved or flat support.")
    if type(pattern["count"]) is not int or not 2 <= pattern["count"] <= 160:
        raise ValueError("Use between two and 160 surface features.")


def rotate(v, angles):
    x, y, z = v
    a, b, c = map(radians, angles)
    y, z = y * cos(a) - z * sin(a), y * sin(a) + z * cos(a)
    x, z = x * cos(b) + z * sin(b), -x * sin(b) + z * cos(b)
    return [x * cos(c) - y * sin(c), x * sin(c) + y * cos(c), z]


def geometry(prop, pattern):
    validate(prop, pattern)
    support = prop["parts"][pattern["part"] - 1]
    rx, ry, rz = [n / 2 for n in support["size"]]
    curved = support["shape"] == "sphere"
    count = pattern["count"]
    cols = max(1, ceil(sqrt(count * rx / rz)))
    rows = ceil(count / cols)
    radius = 0.58 * min(rx / cols, rz / rows)
    # Golden-angle spirals avoid a visible seam on curved faces. A flat panel gets even rows.
    for i in range(count):
        if curved:
            r = 0.94 * sqrt((i + 0.5) / count)
            angle = i * pi * (3 - sqrt(5))
            u, v = r * cos(angle), r * sin(angle)
            depth = sqrt(1 - u * u - v * v)
            rel = [rx * u, -ry * depth, rz * v]
            normal = [u / rx, -depth / ry, v / rz]
        else:
            u = ((i % cols + 0.5) / cols) * 2 - 1
            v = ((i // cols + 0.5) / rows) * 2 - 1
            rel = [rx * u, -ry, rz * v]
            normal = [0, -1, 0]
        pos = [a + b for a, b in zip(support["at"], rotate(rel, support["rotation"]))]
        normal = rotate(normal, support["rotation"])
        length = sqrt(sum(c * c for c in normal))
        nx, ny, nz = [c / length for c in normal]
        rot = [-degrees(asin(max(-1, min(1, nz)))), 0, degrees(atan2(nx, -ny))]

        def stamp(offset, size, color):
            return dict(
                shape="sphere",
                at=[a + offset * b for a, b in zip(pos, (nx, ny, nz))],
                rotation=rot,
                size=size,
                color=color,
            )

        base_radius = radius
        if pattern["motif"] == "eyes":
            radius *= 0.72 + 0.56 * (sin(i * 2.33 + 1) ** 2)
        yield stamp(
            radius * 0.12,
            [radius * 2.05, radius * 0.65, radius * 1.65],
            pattern["base"],
        )
        if pattern["motif"] == "eyes":
            pupil = stamp(
                radius * 0.40,
                [radius * 0.92, radius * 0.41, radius * 1.11],
                pattern["detail"],
            )
            if pattern.get("gaze") == "roaming":
                pupil["gaze"] = dict(phase=i * 2.39996, radius=radius, rotation=rot)
            yield pupil
        radius = base_radius


def pupil_position(piece, seconds):
    gaze = piece["gaze"]
    phase = gaze["phase"]
    # Most of the time the pupil holds its direction. Neighbouring eyes turn at different times.
    step = seconds / 1.37 + phase
    index = int(step)
    t = min(1, max(0, (step - index - 0.72) / 0.24))
    t = t * t * (3 - 2 * t)

    def offset(j):
        return [sin(phase + j * 2.21), 0, 0.64 * cos(phase + j * 3.13)]

    a, b = offset(index), offset(index + 1)
    local = [gaze["radius"] * 0.38 * (u + (v - u) * t) for u, v in zip(a, b)]
    return [u + v for u, v in zip(piece["at"], rotate(local, gaze["rotation"]))]


def focal_point(prop, pattern):
    support = prop["parts"][pattern["part"] - 1]
    offset = rotate([0, -support["size"][1] * 0.5, 0], support["rotation"])
    return [a + b for a, b in zip(support["at"], offset)]
