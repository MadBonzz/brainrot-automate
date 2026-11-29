"""Read a full narration for causal continuity before recording or staging it."""

from copy import deepcopy
import json
from film import planning
from tools.compare_screening import model_reading

VERDICT = planning.obj(
    continuity=planning.choices("coherent minor_gaps broken"),
    assessment=planning.S,
    findings=planning.arr(
        planning.obj(
            line=planning.I,
            kind=planning.choices(
                "repetition stray_words missing_link introduced_late wrong_order lost_rule lost_payoff"
            ),
            explanation=planning.S,
        )
    ),
)


def inspect(folder, beats, outline):
    def check(value):
        if any(not 1 <= f["line"] <= len(beats) for f in value["findings"]):
            raise ValueError("Identify findings by an existing one-based line number.")
        if (value["continuity"] == "coherent") != (len(value["findings"]) == 0):
            raise ValueError(
                "A finding needs a specific gap; a coherent narration has no such gap."
            )

    text = "\n".join(f"{i}. {v['line']}" for i, v in enumerate(beats, 1))
    return model_reading(
        folder,
        "narration-continuity",
        "You are listening to this complete retelling with the images switched off. Read it in order. "
        "Can a first-time listener follow which person or thing a line refers to, what rule is in force, why the protagonist acts, "
        "what exception matters, and how the result follows? Identify actual repetition, stray words, missing causal links or "
        "abrupt changes of event. A comic callback, mystery that is resolved later, a clear flashback, character speech and a pause "
        "are legitimate. Grade the words themselves. Ignore model voice quality, the likely quality of the images and decorative "
        "details lost in adaptation. For a gap, name the exact missing connection and line. Compare the rule and resolution to the "
        "original outline but never fill in a logical link the listener would have to hear.\n"
        + json.dumps(
            dict(narrated=text, original=[s["event"] for s in outline["beats"]]),
            ensure_ascii=False,
        ),
        VERDICT,
        validate=check,
    )


def improve_unfilmed(folder, world, outline, validate):
    original = inspect(folder, world["beats"], outline)
    if not original["findings"]:
        return world
    sch = planning.obj(
        edits=planning.arr(planning.obj(line=planning.I, narration=planning.S))
    )

    def revised(data):
        update = deepcopy(world)
        seen = set()
        for edit in data["edits"]:
            i = edit["line"]
            if i in seen or not 1 <= i <= len(update["beats"]):
                raise ValueError("Edit any existing narration line at most once.")
            seen.add(i)
            update["beats"][i - 1]["line"] = edit["narration"].strip()
        validate(update)
        return update

    changes = model_reading(
        folder,
        "repair-narration",
        "Repair the listed breaks in this retelling. Edit only the necessary existing lines, keep the same first-person voice, "
        "physical actions, cast, props, order and spoken length. Introduce needed information before it is used in a later scene. "
        "Use the exact source plot but fresh words. Preserve callback jokes and the ending. Do not add an unsupported event to cover a gap.\n"
        + json.dumps(
            dict(
                findings=original["findings"],
                lines=world["beats"],
                original=outline["beats"],
            ),
            ensure_ascii=False,
        ),
        sch,
        validate=revised,
    )
    updated = revised(changes)
    check = inspect(folder, updated["beats"], outline)
    grade = lambda x: (
        ["coherent", "minor_gaps", "broken"].index(x["continuity"]),
        len(x["findings"]),
    )
    selected = grade(check) < grade(original)
    planning.save(
        folder / "story-revision.json",
        dict(
            initial=original, proposed=check, edits=changes["edits"], selected=selected
        ),
    )
    return updated if selected else world
