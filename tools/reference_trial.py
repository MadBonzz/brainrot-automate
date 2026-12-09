"""Run and compare fresh episodes from local source movies and their transcripts."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from film import planning, screening


def compare_reference(row, sources, output, quality, pickup_rounds=2, dense=False):
    from tools.compare_screening import compare, motion_evidence
    from tools.reference_inputs import reference_outline
    from tools.reference_performance import direct_reference

    base = output / row["id"]
    base.mkdir(exist_ok=True)
    outline = reference_outline(row, sources, base, dense=dense)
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
    if dense:
        args.append("--verify")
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
        help="Add six-second source observations and require release screening. Requires full movies.",
    )
    parser.add_argument(
        "--pickup-rounds",
        type=int,
        default=2,
        help="Maximum filmed attempts per failed narration interval. Use zero for a first-cut comparison.",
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

    runner = partial(compare_reference, pickup_rounds=args.pickup_rounds, dense=args.dense_source_review)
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
