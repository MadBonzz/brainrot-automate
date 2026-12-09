"""Finish a diagnostic cut when a normal setup fails, using separately directed Blender takes."""

from pathlib import Path
import concurrent.futures
import os
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from film import (
    audio,
    continuity,
    ensemble_movie,
    ensemble_review,
    planning,
    render_queue,
    screening,
)
from film.storage import job_lock
from tools.reference_inputs import read
from tools.reference_pickup import reshoot


def link_or_copy(source, dest):
    if dest.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, dest)
    except OSError:
        shutil.copyfile(source, dest)


def prepared_lines(job, story, plan, assets):
    """Reconstruct timings only for old jobs without a saved screening timeline."""
    fps = plan["fps"]
    offset = 0
    lines = []
    effects = []
    for i, (beat, shot) in enumerate(zip(story["beats"], plan["shots"]), 1):
        if beat.get("pickup"):
            raise ValueError("A grouped pickup needs its original screening manifest.")
        secs = shot["frames"] / fps
        begin = offset / fps
        pcm, _ = audio.narration(
            beat["line"], job, shutil.which("ffmpeg") or "ffmpeg", assets
        )
        pace, _ = ensemble_movie.narration_budget(secs, len(pcm) / audio.RATE, 0)
        speech_end = begin + min(secs, len(pcm) / audio.RATE / pace)
        lines.append(
            dict(
                id=f"beat-{i:02}",
                start=begin,
                end=begin + secs,
                speech_start=begin,
                speech_end=speech_end,
                speed=pace,
                say=beat["line"],
                evidence=beat["visible"],
            )
        )
        effects.extend(
            (begin + secs * e["at"], e["kind"]) for e in shot["shot"]["sounds"]
        )
        offset += shot["frames"]
    return dict(
        title=story["title"],
        fps=fps,
        frames=offset,
        lines=lines,
        accompaniment=dict(effects=effects),
    )


def recover(job, quality, assets, queue=None):
    """Preserve each normal shot. Replace a rejected shot with an actual new filmed take and retain its verdict."""
    assets = assets.resolve()
    queue = queue or assets
    output = job / quality
    final = output / "movie.mp4"
    with job_lock(job):
        if final.exists() and (output / "screening.json").exists():
            return final
        timeline = read(output / "timeline.json")
        if timeline.get("vistas"):
            raise ValueError(
                "Apply any additional location-view edit before using this recovery path."
            )
        story = read(job / "story.json")
        key = continuity.signature(
            [
                timeline,
                screening.movie_hash(output / "mix.wav"),
                ensemble_movie.renderer_version(),
            ]
        )
        working = output / "recovery" / key
        working.mkdir(parents=True, exist_ok=True)
        manifest = timeline.get("screening") or prepared_lines(job, story, timeline, assets)
        used = []
        new = []
        total = 0
        for i, original in enumerate(timeline["shots"], 1):
            native = Path(original["clip"])
            if not native.is_file() and Path(original["shared"]).is_file():
                link_or_copy(Path(original["shared"]), native)
            if native.is_file():
                used.append(dict(original))
                total += 1
            else:
                copied = dict(
                    original,
                    clip=str(working / f"native-{i:03}.mp4"),
                    shared=str(working / "native-cache" / f"{i:03}.mp4"),
                )
                new.append(i)
                used.append(copied)
        plan = dict(timeline, shots=used)
        temp = working / "setups.json"
        planning.save(temp, plan)
        print(
            f"{story['title']}: {total} normal setups already filmed, {len(new)} to film or reblock.",
            flush=True,
        )
        with render_queue.slot(queue), (working / "native-blender.log").open(
            "a"
        ) as log:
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
                    str(ROOT / "tools/render_reference_setups.py"),
                    "--",
                    str(temp),
                ],
                check=True,
                stdout=log,
                stderr=log,
            )
        failed = [i for i, shot in enumerate(used) if not Path(shot["clip"]).exists()]
        gaps = [
            {
                "id": f"line-{i:02}",
                "status": "unclear",
                "reason": "Native setup passed its geometry checks.",
            }
            for i in range(1, len(used) + 1)
        ]
        for idx in failed:
            receipt = working / f"setup-{idx+1:03}.json"
            if not receipt.exists():
                raise ValueError(
                    "Native renderer produced neither a clip nor a geometry finding."
                )
            gaps[idx]["reason"] = read(receipt)["reason"]
        cut_info = dict(
            lines=gaps,
            examples=[],
            candidate_sha256=key,
            main_gaps=[gaps[i]["reason"] for i in failed],
        )

        def replace(i):
            pick = reshoot(job, final, cut_info, queue, index=i, manifest=manifest)
            print("Second unit", story["title"], i + 1, pick["status"], flush=True)
            return (i, pick)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            pickups = dict(pool.map(replace, failed))
        sources = []
        edits = []
        for idx, shot in enumerate(used):
            path = Path(pickups[idx]["clip"] if idx in pickups else shot["clip"])
            if not ensemble_review.correct_clip(
                path,
                "ffprobe",
                plan["width"],
                plan["height"],
                plan["fps"],
                shot["frames"],
            ):
                raise ValueError(f"Missing correctly timed filmed setup {idx+1}.")
            fname = f"shot-{idx+1:03}.mp4"
            link_or_copy(path, working / fname)
            shot["clip"] = str(working / fname)
            sources.append("file " + fname)
            edits.append(
                dict(
                    beat=idx + 1,
                    method="second-unit" if idx in pickups else "ensemble",
                    sha256=screening.movie_hash(path),
                    **(
                        {"finding": gaps[idx]["reason"], "review": pickups[idx]}
                        if idx in pickups
                        else {}
                    ),
                )
            )
        planning.save(working / "edit-sources.json", edits)
        for name in ("lines.ass", "mix.wav"):
            link_or_copy(output / name, working / name)
        (working / "clips.txt").write_text("\n".join(sources) + "\n", encoding="utf8")
        ensemble_movie.encode_picture(working, plan, [], "ffmpeg")
        audit = ensemble_review.audit(
            plan, working / "movie.partial.mp4", "ffmpeg", "ffprobe"
        )
        planning.save(working / "render-review.json", audit)
        planning.save(working / "screening.json", manifest)
        (working / "movie.partial.mp4").replace(working / "movie.mp4")
        screening.inspect(working / "movie.mp4", assets)
        for n in (
            "screening.json",
            "audio-checks.json",
            "render-review.json",
            "edit-sources.json",
        ):
            shutil.copyfile(working / n, output / n)
        planning.save(output / "picture-edit.json", plan)
        link_or_copy(working / "movie.mp4", final)
        screening.review_page(final, read(working / "screening.json"))
        return final
