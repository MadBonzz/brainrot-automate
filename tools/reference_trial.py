"""Run and compare fresh episodes from local source movies and their transcripts."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from film import (
    continuity,
    ensemble,
    ensemble_review,
    planning,
    screening,
    visual_review,
)


def source_notes(movie, transcript, job, seconds):
    """Read source pictures independently before reconstructing cause and effect."""
    chunks = []
    for start in range(0, seconds, 6):
        end = min(start + 6, seconds)
        part = job / f"ref-{start:03}"
        part.mkdir(exist_ok=True)
        image = visual_review.sheet(movie, dict(start=start, end=end), part, "ffmpeg")
        key = continuity.signature([screening.movie_hash(image), visual_review.OBSERVE])
        receipt = part / (key + ".json")
        if not receipt.exists():
            notes = planning.generate(
                visual_review.OBSERVE, visual_review.OBSERVATION, part, images=[image]
            )
            planning.check(notes, visual_review.OBSERVATION)
            planning.save(receipt, notes)
        chunks.append(
            dict(start=start, end=end, **json.loads(receipt.read_text(encoding="utf8")))
        )
    schema = planning.obj(
        events=planning.arr(planning.S),
        relationships=planning.arr(planning.S),
        continuity=planning.S,
        visual_tests=planning.arr(planning.S),
    )

    def validate(data):
        if not data["events"] or not data["visual_tests"]:
            raise ValueError(
                "Identify the actual story events and independently observable visual tests."
            )

    prompt = (
        "Reconstruct the story from its ordered transcript and these silent observations. "
        "Record rule, goal, subsequent choices, causal bridges, final consequence, comic details, "
        "relative actor positions and prop ownership. Identify visible source intervals that test these. "
        "Distinguish uncertainty. Paraphrase the story without quoting its narration.\n"
        + json.dumps(
            dict(transcript=transcript, observations=chunks), ensure_ascii=False
        )
    )
    return planning.stage(
        job, "source-outline-" + continuity.signature(prompt), schema, prompt, validate
    )


def trial(row, sources, output, quality):
    key = row["id"]
    source = sources / (key + ".mp4")
    words = sources / (key + ".txt")
    if not source.exists() or not words.exists():
        return dict(status="missing source media or transcript")
    stream, _ = ensemble_review.video_info(source, "ffprobe")
    seconds = round(float(stream["duration"]))
    if not 12 <= seconds <= 180:
        raise ValueError(
            "The source exceeds the episode duration supported by this pipeline."
        )
    text = words.read_text(encoding="utf8").strip()
    if not text:
        raise ValueError("The source transcript is empty.")
    identity = continuity.signature([screening.movie_hash(source), text])
    job = output / key / identity
    job.mkdir(parents=True, exist_ok=True)
    outline = source_notes(source, text, job, seconds)
    prompt = (
        "Adapt the following source beat order and relationships. Preserve the cause, exception, "
        "payoff and motives. Write fresh narration with audible transitions. "
        "Each beat needs a role and its one-based earlier cause; use zero for a setup.\n"
        + json.dumps(outline)
    )
    schema = dict(
        ensemble.STORY,
        properties={**ensemble.STORY["properties"], "source_cut": planning.S},
    )

    def check(story):
        ensemble.check_story(story)
        planning.check_narration((i, b["line"]) for i, b in enumerate(story["beats"]))
        verdict = continuity.listen(job, [b["line"] for b in story["beats"]])
        if verdict["verdict"] != "pass":
            raise ValueError(verdict["correction"])

    planning.stage(
        job,
        "story",
        schema,
        prompt,
        check,
        dict(source_cut=row["url"], seconds=seconds),
    )
    planning.save(
        job / "request.json",
        dict(idea=prompt, seconds=seconds, format=2, generated=True),
    )
    process = subprocess.run(
        [
            sys.executable,
            str(ROOT / "movie.py"),
            "--resume",
            str(job),
            "--quality",
            quality,
            "--verify",
            "--asset-dir",
            str(output / "assets"),
        ],
        check=False,
    )
    cut = job / quality / "movie.mp4"
    if process.returncode:
        cut = cut.with_name("review-candidate.mp4")
        if not cut.is_file():
            process.check_returncode()
    report_path = cut.parent / "model-visual-review.json"
    if not report_path.exists() or json.loads(
        report_path.read_text(encoding="utf8")
    ).get("sha256") != screening.movie_hash(cut):
        report_path = visual_review.review(cut)
    report = json.loads(report_path.read_text(encoding="utf8"))
    if report["sha256"] != screening.movie_hash(cut):
        raise ValueError("The visual reading does not match the candidate encode.")
    comparison = planning.obj(
        status=planning.choices("meets_reference needs_revision"),
        gaps=planning.arr(planning.S),
        evidence=planning.arr(planning.S),
    )
    compare = (
        "Compare the independently observed candidate to the source tests. Assess narrative "
        "progression, screen geography, motivated motion, legible prop contacts, environmental scale "
        "and timing. Identify specific failed source/candidate intervals. If sampled evidence is "
        "insufficient, return needs_revision.\n"
        + json.dumps([outline, report], ensure_ascii=False)
    )

    def validate_comparison(result):
        if not result["evidence"] or (
            result["status"] == "meets_reference" and result["gaps"]
        ):
            raise ValueError(
                "Give observable evidence and resolve any outstanding gaps."
            )

    result = planning.stage(
        job,
        "comparison-" + continuity.signature(compare),
        comparison,
        compare,
        validate_comparison,
    )
    return dict(
        **(dict(result, status="needs_revision") if process.returncode else result),
        release_passed=process.returncode == 0,
        movie=str(cut),
        source_sha256=screening.movie_hash(source),
        candidate_sha256=report["sha256"],
    )


def compare_reference(row, sources, output, quality, pickup_rounds=2):
    from tools.compare_screening import compare, motion_evidence
    from tools.reference_inputs import reference_outline
    from tools.reference_performance import direct_reference

    base = output / row["id"]
    base.mkdir(exist_ok=True)
    outline = reference_outline(row, sources, base)
    digest = screening.movie_hash(outline)
    job = base / digest[:16]
    job.mkdir(exist_ok=True)
    # Keep cached performances bound to the actual source and its independent reading.
    import shutil

    shutil.copytree(outline.parent, job / "source", dirs_exist_ok=True)
    ref, clock = motion_evidence(sources, row["id"])
    direct_reference(job, row, ref, clock)
    story = json.loads((job / "story.json").read_text(encoding="utf8"))
    planning.save(
        job / "request.json",
        dict(
            idea="Adapt " + row["title"],
            seconds=story["seconds"],
            format=2,
            generated=True,
        ),
    )
    assets = output / "assets"
    args = [
        sys.executable,
        str(ROOT / "movie.py"),
        "--resume",
        str(job),
        "--asset-dir",
        str(assets),
        "--quality",
        quality,
    ]
    cut = job / quality / "movie.mp4"
    process = subprocess.run(args, check=False)
    if process.returncode:
        rejected = cut.with_name("review-candidate.mp4")
        if rejected.is_file():
            cut = rejected
        elif (cut.parent / "timeline.json").is_file():
            from tools.reference_recovery import recover

            cut = recover(job, quality, assets)
        else:
            process.check_returncode()
    verdict = compare(cut, job / "source/source.json", ref, assets=assets, clock=clock)
    if verdict["verdict"] == "needs_revision" and pickup_rounds:
        from tools.reference_pickup import revise

        planning.save(job / "initial-comparison.json", verdict)
        cut, verdict = revise(job, cut, verdict, assets, ref, clock, pickup_rounds)
    result = {
        **verdict,
        "status": verdict["verdict"] if not process.returncode else "needs_revision",
        "movie": str(cut),
        "reference": row,
    }
    planning.save(job / "comparison.json", result)
    return result


def main():
    from concurrent.futures import ThreadPoolExecutor, as_completed

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "sources",
        type=Path,
        help="Per ID, provide .mp4 and .txt, or a folder with all.jpg, board-info.json, and spoken.json.",
    )
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--list", type=Path, default=ROOT / "tests/fixtures/reference_holdout.json"
    )
    parser.add_argument(
        "--quality", choices=("preview", "review", "final"), default="preview"
    )
    parser.add_argument(
        "--jobs", type=int, default=1, help="Number of titles to process concurrently."
    )
    parser.add_argument(
        "--dense-source-review",
        action="store_true",
        help="Use the original six-second source analysis and release-screening path. Requires full movies.",
    )
    parser.add_argument(
        "--pickup-rounds",
        type=int,
        default=2,
        help="Maximum filmed attempts at the most consequential failed narration interval in each compact trial.",
    )
    args = parser.parse_args()
    if not 0 <= args.pickup_rounds <= 5:
        parser.error("--pickup-rounds must be between 0 and 5")
    if not 1 <= args.jobs <= 32:
        parser.error("--jobs must be from 1 through 32")
    rows = json.loads(args.list.read_text(encoding="utf8"))
    if len({r["id"] for r in rows}) != len(rows):
        parser.error("Reference IDs must be distinct")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    results = [None] * len(rows)
    from functools import partial

    runner = (
        trial
        if args.dense_source_review
        else partial(compare_reference, pickup_rounds=args.pickup_rounds)
    )
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        work = {
            pool.submit(runner, row, args.sources.resolve(), output, args.quality): i
            for i, row in enumerate(rows)
        }
        for n, completed in enumerate(as_completed(work), 1):
            i = work[completed]
            row = rows[i]
            try:
                result = completed.result()
            except (
                ValueError,
                RuntimeError,
                OSError,
                subprocess.CalledProcessError,
            ) as error:
                result = {"status": "blocked", "reason": str(error)}
            results[i] = dict(
                reference=row, **{k: v for k, v in result.items() if k != "reference"}
            )
            print(
                f"{n}/{len(rows)} {row['creator']} — {row['title']} — {result['status']}",
                flush=True,
            )
            planning.save(
                output / "results.json", [r for r in results if r is not None]
            )
    return (
        0 if results and all(r["status"] == "meets_reference" for r in results) else 1
    )


if __name__ == "__main__":
    sys.exit(main())
