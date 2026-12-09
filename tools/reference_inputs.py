"""Read complete timed speech and either decoded source footage or its official storyboard."""

import json
import math
import subprocess
from film import continuity, planning as p, screening


read = p.read


def generate(prompt, schema, folder, images=(), validator=None):
    return p.stage(folder, None, schema, prompt, validator, attempts=4, images=images)


def dense_observations(movie, target, length):
    from film import visual_review

    windows = []
    for start in range(0, math.ceil(length), 6):
        end = min(start + 6, length)
        folder = target / f"ref-{start:03}"
        folder.mkdir(exist_ok=True)
        image = visual_review.sheet(movie, dict(start=start, end=end), folder, "ffmpeg")
        key = continuity.signature([screening.movie_hash(image), visual_review.OBSERVE])
        notes = p.stage(folder, key, visual_review.OBSERVATION, visual_review.OBSERVE, images=[image])
        windows.append(dict(start=start, end=end, **notes))
    return windows


def pages(target, seconds, movie=None, board_dir=None):
    from PIL import Image, ImageDraw

    size = (112, 196)
    if movie:
        data = subprocess.check_output(
            [
                "ffmpeg",
                "-threads",
                "2",
                "-v",
                "error",
                "-i",
                str(movie),
                "-vf",
                "fps=1/2,scale=112:196",
                "-threads",
                "1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            ]
        )
        stride = size[0] * size[1] * 3
        shots = [
            (1 + 2 * j, Image.frombytes("RGB", size, data[i : i + stride]))
            for j, i in enumerate(range(0, len(data) - stride + 1, stride))
        ]
    else:
        meta = read(board_dir / "board-info.json")
        w, h = meta["width"], meta["height"]
        board = Image.open(board_dir / "all.jpg")
        cols = board.width // w
        shots = []
        for i in range(meta["count"]):
            t = i * meta["step_ms"] / 1000
            if t >= seconds:
                break
            x, y = (i % cols) * w, (i // cols) * h
            shots.append((t, board.crop((x, y, x + w, y + h)).resize(size)))
    if not shots:
        raise ValueError("The reference supplied no pictures.")
    output = []
    for start in range(0, len(shots), 24):
        chunk = shots[start : start + 24]
        page = Image.new(
            "RGB",
            (size[0] * 6, (size[1] + 18) * math.ceil(len(chunk) / 6)),
            (16, 20, 25),
        )
        drawing = ImageDraw.Draw(page)
        for index, (t, im) in enumerate(chunk):
            x = index % 6 * size[0]
            y = index // 6 * (size[1] + 18)
            page.paste(im, (x, y))
            drawing.text((x + 2, y + size[1] + 1), f"{t:.1f}s", fill="white")
        path = target / f"source-{start//24+1:02}.jpg"
        page.save(path, quality=92)
        output.append(path)
    return output


def reference_outline(row, sources, job, dense=False):
    key = row["id"]
    source_dir = sources / key
    mp4 = sources / (key + ".mp4")
    movie = mp4 if mp4.is_file() else None
    if (source_dir / "spoken.json").exists():
        transcript = read(source_dir / "spoken.json")
    else:
        transcript = (sources / (key + ".txt")).read_text(encoding="utf8").strip()
    if not transcript:
        raise ValueError("The source needs spoken narration.")
    if (source_dir / "board-info.json").exists():
        length = read(source_dir / "board-info.json")["seconds"]
    elif movie:
        length = round(
            float(
                subprocess.check_output(
                    [
                        "ffprobe",
                        "-v",
                        "error",
                        "-show_entries",
                        "format=duration",
                        "-of",
                        "csv=p=0",
                        str(movie),
                    ]
                )
            )
        )
    else:
        raise ValueError(
            "Supply a reference movie or its official storyboard and timing metadata."
        )
    target = job / "source"
    target.mkdir(exist_ok=True, parents=True)
    if not 12 <= length <= 180:
        raise ValueError("The episode supports 12–180 seconds.")
    evidence = source_dir / "all.jpg" if (source_dir / "all.jpg").is_file() else movie
    if not evidence or (dense and not movie):
        raise ValueError("This mode requires a reference movie and its transcript.")
    inputs = [screening.movie_hash(evidence), transcript, row, length]
    if dense:
        inputs.append(("dense", screening.movie_hash(movie)))
    key = continuity.signature(inputs)
    path = target / "source.json"
    if path.exists() and read(path).get("input_digest") == key:
        return path
    # An official board preserves the creator's clock even when a matched copy runs faster.
    has_board = (source_dir / "board-info.json").is_file() and (
        source_dir / "all.jpg"
    ).is_file()
    pics = pages(target, length, None if has_board else movie, source_dir)
    note = generate(
        "Read only physically visible evidence in these chronological timestamped frames. "
        "Give 8–14 timed tests covering the beginning, middle and ending, names by appearance only. "
        "Describe paths, object handling, changes of setting and camera. Distinguish what sparse images cannot prove.",
        p.obj(
            tests=p.arr(p.obj(time=p.N, visible=p.S)), visual_style=p.S, uncertain=p.S
        ),
        target,
        pics,
    )
    if dense:
        note["windows"] = dense_observations(movie, target, length)
    schema = p.obj(
        lead=p.S,
        cast=p.arr(p.S),
        premise=p.S,
        ending=p.S,
        beats=p.arr(p.obj(at=p.N, event=p.S, picture=p.S)),
        uncertain=p.S,
    )

    def verify(v):
        times = [b["at"] for b in v["beats"]]
        if (
            len(times) < 10
            or times != sorted(times)
            or times[-1] < 0.68 * length
            or times[-1] > length
        ):
            raise ValueError(
                "Cover the full source through the final event with chronological timestamps."
            )

    story = generate(
        "Reconstruct the first-person story from the complete transcript and silent observations. "
        "Use fresh wording, keep the identities, rule, motives, loophole, comic details, choices and ending. "
        "Give 12–18 causal, timestamped beats, each with a visual comparison test. Mark uncertainty.\n"
        + json.dumps(
            dict(
                title=row["title"],
                duration=length,
                transcript=transcript,
                pictures=note,
            ),
            ensure_ascii=False,
        ),
        schema,
        target,
        validator=verify,
    )
    story.update(
        input_digest=key,
        source=row,
        duration=length,
        visual=note,
        reference_mode=(
            "decoded movie + transcript"
            if not has_board
            else "official storyboards + transcript"
        ),
    )
    p.save(path, story)
    return path
