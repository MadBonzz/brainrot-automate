"""Run and compare fresh episodes from local source movies and their transcripts."""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from film import continuity, ensemble, ensemble_review, planning, screening, visual_review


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
            notes = planning.generate(visual_review.OBSERVE, visual_review.OBSERVATION, part, images=[image])
            planning.check(notes, visual_review.OBSERVATION)
            planning.save(receipt, notes)
        chunks.append(dict(start=start, end=end, **json.loads(receipt.read_text(encoding="utf8"))))
    schema = planning.obj(
        events=planning.arr(planning.S),
        relationships=planning.arr(planning.S),
        continuity=planning.S,
        visual_tests=planning.arr(planning.S),
    )

    def validate(data):
        if not data["events"] or not data["visual_tests"]:
            raise ValueError("Identify the actual story events and independently observable visual tests.")

    prompt = (
        "Reconstruct the story from its ordered transcript and these silent observations. "
        "Record rule, goal, subsequent choices, causal bridges, final consequence, comic details, "
        "relative actor positions and prop ownership. Identify visible source intervals that test these. "
        "Distinguish uncertainty. Paraphrase the story without quoting its narration.\n"
        + json.dumps(dict(transcript=transcript, observations=chunks), ensure_ascii=False)
    )
    return planning.stage(job, "source-outline-" + continuity.signature(prompt), schema, prompt, validate)


def trial(row, sources, output, quality):
    key = row["id"]
    source = sources / (key + ".mp4")
    words = sources / (key + ".txt")
    if not source.exists() or not words.exists():
        return dict(status="missing source media or transcript")
    stream, _ = ensemble_review.video_info(source, "ffprobe")
    seconds = round(float(stream["duration"]))
    if not 12 <= seconds <= 180:
        raise ValueError("The source exceeds the episode duration supported by this pipeline.")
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
    schema = dict(ensemble.STORY, properties={**ensemble.STORY["properties"], "source_cut": planning.S})

    def check(story):
        ensemble.check_story(story)
        planning.check_narration((i, b["line"]) for i, b in enumerate(story["beats"]))
        verdict = continuity.listen(job, [b["line"] for b in story["beats"]])
        if verdict["verdict"] != "pass":
            raise ValueError(verdict["correction"])

    planning.stage(job, "story", schema, prompt, check, dict(source_cut=row["url"], seconds=seconds))
    planning.save(job / "request.json", dict(idea=prompt, seconds=seconds, format=2, generated=False))
    subprocess.run(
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
        check=True,
    )
    cut = job / quality / "movie.mp4"
    report = json.loads((cut.parent / "model-visual-review.json").read_text(encoding="utf8"))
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
        "insufficient, return needs_revision.\n" + json.dumps([outline, report], ensure_ascii=False)
    )

    def validate_comparison(result):
        if not result["evidence"] or (result["status"] == "meets_reference" and result["gaps"]):
            raise ValueError("Give observable evidence and resolve any outstanding gaps.")

    result = planning.stage(
        job, "comparison-" + continuity.signature(compare), comparison, compare, validate_comparison
    )
    return dict(
        **result,
        movie=str(cut),
        source_sha256=screening.movie_hash(source),
        candidate_sha256=report["sha256"],
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("sources", type=Path, help="Each video ID has a .mp4 and a .txt transcript.")
    p.add_argument("output", type=Path)
    p.add_argument("--list", type=Path, default=ROOT / "tests/fixtures/reference_holdout.json")
    p.add_argument("--quality", choices=("preview", "review", "final"), default="preview")
    a = p.parse_args()
    rows = json.loads(a.list.read_text(encoding="utf8"))
    out = a.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    results = []
    for i, row in enumerate(rows, 1):
        print(f"{i}/{len(rows)} {row['creator']} — {row['title']}", flush=True)
        try:
            result = trial(row, a.sources.resolve(), out, a.quality)
        except (ValueError, RuntimeError, OSError, subprocess.CalledProcessError) as exc:
            result = dict(status="blocked", reason=str(exc))
        results.append(dict(reference=row, **result))
        planning.save(out / "results.json", results)
    return 0 if results and all(r["status"] == "meets_reference" for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
