"""Turn costume descriptions into attached geometry; render only literal insignia as type."""

import json
import math
import re
from . import planning as p

JOINTS = "head spine arm1 arm-1 elbow1 elbow-1 wrist1 wrist-1 leg1 leg-1 knee1 knee-1"
PAINT = p.choices("natural " + " ".join(p.COLOR["enum"]))
PIECE = p.obj(joint=p.choices(JOINTS), shape=p.choices("box sphere cylinder cone ring sail"),
              at=p.arr(p.N), size=p.arr(p.N), rotation=p.arr(p.N), color=p.COLOR)
STYLE = p.obj(id=p.S, badge=p.S, skin_paint=PAINT, trim_parts=p.arr(PIECE))


def literal_badge(text):
    text = " ".join(text.split())
    if (not text or len(text) > 12 or len(text.split()) > 2 or
        text.casefold() in {"none", "no badge", "n/a", "plain", "empty"}):
        return ""
    return text


def validate(look):
    pieces = look.get("trim_parts", [])
    if len(pieces) > 30:
        raise ValueError("Use at most 30 attached costume pieces.")
    for part in pieces:
        for key, limit in (("at", 2.1), ("size", 2.4), ("rotation", 360)):
            values = part[key]
            if len(values) != 3 or any(not math.isfinite(x) or abs(x) > limit for x in values):
                raise ValueError(f"Costume {key} requires three finite joint-local values within {limit}.")
        if min(part["size"]) <= 0:
            raise ValueError("Costume pieces need positive dimensions.")


def design(job, looks, source=None, images=()):
    from .continuity import signature
    prompt = ("Design the clothing and nonhuman silhouettes on these reusable articulated block rigs. "
              "Badge is ONLY the literal printed rank/initials, maximum 12 characters, otherwise empty. "
              "An appearance description provided in an old badge field is a costume brief. Build it as "
              "geometry; never print it. Use natural skin for humans or a named paint for creatures. "
              "For distinctive markings, ears, horns, geometric masks, stripes, reflective collar, fins or "
              "story-specific uniform, use 2 to 18 real colored pieces parented to the joint they move with. "
              "Keep eyes and mouth unobstructed. Ordinary actors can use zero additional pieces. "
              "Head is 0.88 wide, faces -Y, forehead at z .46, hair at .62, cheeks x +/-.43. "
              "Chest is .84 wide, front y -.32, center z .36. Arms and forearms extend .42 down "
              "their local Z. Accessory dimensions use scene units, rotations use degrees. "
              "Describe no text except the literal badge. Supply every existing cast id once.\n"
              + json.dumps({"cast": looks, "source": source}, ensure_ascii=False))
    from .screening import movie_hash
    cache = "wardrobe-" + signature([prompt, [movie_hash(im) for im in images]])
    def check(result):
        if [style["id"] for style in result["looks"]] != [a["id"] for a in looks]:
            raise ValueError("Keep the cast IDs and order.")
        for style in result["looks"]:
            validate(style)
            if style["badge"] != literal_badge(style["badge"]):
                raise ValueError("Badges contain only a short literal rank, initial or word.")
    schema=p.obj(looks=p.arr(STYLE))
    if images:
        path=job/(cache+".json")
        if path.exists():
            data=json.loads(path.read_text(encoding="utf8"))
            check(data)
        else:
            prompt2=prompt
            for attempt in range(3):
                data=p.generate(prompt2,schema,job,images)
                try:
                    p.check(data,schema)
                    check(data)
                    break
                except ValueError as error:
                    if attempt==2:
                        raise
                    prompt2=prompt+"\nCorrect this error: "+str(error)
            p.save(path,data)
    else:
        data=p.stage(job,cache,schema,prompt,check)
    return [dict(a, **style) for a,style in zip(looks,data["looks"])]
