"""Independent readings of what the audience is told, before the director sees a shot list."""

import hashlib
import json
from . import planning as p

ACTION_KINDS = "handoff convey tether display vanish inscribe append"
CLAIMS = p.obj(beats=p.arr(p.obj(number=p.I, claims=p.arr(p.obj(kind=p.choices(ACTION_KINDS), words=p.S)))))
LISTEN = p.obj(verdict=p.choices("pass revise"), problem=p.S, correction=p.S)


def signature(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]


def claims(job, story):
    lines = [b["line"] for b in story["beats"]]

    def verify(result):
        if [b["number"] for b in result["beats"]] != list(range(1, len(lines) + 1)):
            raise ValueError("Return every numbered passage in order.")
        for line, beat in zip(lines, result["beats"]):
            for claim in beat["claims"]:
                words = p.spoken_words(claim["words"])
                if not words or (" " + words + " ") not in (" " + p.spoken_words(line) + " "):
                    raise ValueError("Quote the spoken words that promise this visible action.")

    return p.stage(
        job,
        "spoken-actions-" + signature([ACTION_KINDS, lines]),
        CLAIMS,
        "Read these spoken passages without their direction. Identify every physical transfer of an item "
        "between people (handoff), a load traveling between carriers or containers (convey), being pulled by a visible line (tether), a person shown on a device "
        "(display), an object disappearing (vanish), changed written text or number (inscribe), or a new entry added to a list, panel or register (append). "
        "Split conjunctions and repeated transfers into individual events, in spoken order. "
        "Each claim quotes contiguous words from its passage. Ordinary camera views and ordinary walking "
        "are outside these action types. Include each passage even when its list is empty.\n"
        + json.dumps(lines),
        verify,
    )


def check_coverage(expected, shots):
    for row, shot in zip(expected, shots):
        actions = list(shot.get("physical", {}).get("actions", []))
        # A creature crawling from one host to the next follows a body attachment
        # path. It does not use the cargo sockets on two stationary objects.
        actors = {a["id"] for a in shot.get("actors", [])}
        latest = {}
        for event in sorted(shot.get("events", []), key=lambda e: e["start"]):
            who, _, joint = event["anchor"].partition("@")
            prior = latest.get(event["id"])
            if (prior and who in actors and prior[0] != who and prior[0] in actors and
                    joint in ("head", "spine") and prior[1] in ("head", "spine") and
                    event["end"] > event["start"] and
                    any(event["id"] in cam["focus"] for cam in shot.get("cameras", []))):
                actions.append({"kind": "convey", "start": event["start"]})
            latest[event["id"]] = (who, joint)
        actions.sort(key=lambda a: a["start"])
        offset = 0
        for claim in row["claims"]:
            while offset < len(actions) and actions[offset]["kind"] != claim["kind"]:
                offset += 1
            if offset == len(actions):
                raise ValueError(
                    f"Passage {row['number']} still needs {claim['kind']} for “{claim['words']}”."
                )
            offset += 1


def listen(job, passages):
    prompt = (
        "Listen as a first-time viewer. These are the exact consecutive lines in the final cut. "
        "Read only these words. Trace one person's goal, each discovery or setback, the decision and payoff. "
        "At each transition ask why the next thing happens, how a new object or person arrived, and why "
        "it matters now. Allow purposeful time cuts, jokes and a mystery that later pays off. Reject "
        "abrupt unrelated episodes, missing premises, repeated revelations, unexplained labels, or a "
        "conclusion unsupported by the spoken setup. Quote the first broken transition and explain "
        "the missing bridge in correction.\n" + json.dumps(passages, ensure_ascii=False)
    )
    return p.stage(job, "listener-" + signature(prompt), LISTEN, prompt, lambda _: None)
