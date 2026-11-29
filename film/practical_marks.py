"""Place literal story markings on the moving surface of a hinged practical."""


def door_words(spec):
    text = " ".join((spec.get("marking") or spec.get("text", "")).split())
    return (
        text
        if text and text.upper() not in ("OPEN", "CLOSED") and len(text) <= 32
        else ""
    )


def apply(spec, root):
    if spec["kind"] != "door" or not door_words(spec):
        return
    from animate import label

    hinge = next((child for child in root.children if child.get("door_hinge")), None)
    if hinge is None or any(obj.get("door_marking") for obj in hinge.children):
        return
    text = door_words(spec)
    # Offset x by the hinge's left-edge origin. The door swings with its inscription.
    lettering = label(
        text,
        (0.765, -0.207, 2.35),
        min(0.69, 1.25 / max(1, len(text)) * 1.4),
        "ivory",
        hinge,
    )
    lettering["door_marking"] = True
