"""Create an original vertical film with Codex, Blender and FFmpeg."""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys

from film import assets, ensemble, ensemble_movie, planning, screenplay, stage_repair, visual_review
from film.storage import job_lock

ROOT = Path(__file__).resolve().parent


def locate(name):
    exe = shutil.which(name)
    if not exe and sys.platform == 'darwin' and name == 'blender':
        for apps in (Path('/Applications'), Path.home()/'Applications'):
            candidate = apps/'Blender.app/Contents/MacOS/Blender'
            if os.access(candidate, os.X_OK):
                return str(candidate)
    if not exe and os.name == 'nt' and name == 'blender':
        base = Path(os.environ.get('ProgramFiles', 'C:/Program Files'))/'Blender Foundation'
        exe = next(iter(sorted(base.glob('Blender */blender.exe'), reverse=True)), None)
    if not exe:
        raise RuntimeError(f'{name} is missing. See README.md for setup.')
    return str(exe)


def args():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--idea', help='Optional premise. Codex invents one if omitted.')
    p.add_argument('--seconds', type=int, default=45, help='Approximate writing target, 12–180 seconds.')
    p.add_argument('--quality', choices=['preview', 'review', 'final'], default='final')
    group = p.add_mutually_exclusive_group()
    p.add_argument('--verify', action='store_true', help='Require spoken-story and decoded-picture review also for a preview or saved demo.')
    p.add_argument('--screenplay', type=Path, help='Cut a saved ensemble film to this spoken script and its staged takes.')
    group.add_argument('--demo', action='store_true', help='Render the built-in example offline unless --verify is set.')
    group.add_argument('--resume', type=Path, help='Reuse a prior job and valid completed stages.')
    group.add_argument('--from-plan', type=Path, help='Render a folder containing story.json and direction.json.')
    group.add_argument('--list-cast', action='store_true', help='List saved character IDs and exit.')
    group.add_argument('--list-prop-kinds', action='store_true', help='List built-in prop designs and the custom kind.')
    group.add_argument('--list-props', action='store_true', help='List named recurring props and exit.')
    group.add_argument('--list-actions', action='store_true', help='List the available character actions.')
    p.add_argument('--prop-id', type=assets.character_id, help='Save a clue design by name, or use that saved prop.')
    p.add_argument('--lead', type=assets.character_id, help='Use or create this named lead character.')
    p.add_argument('--witness', type=assets.character_id, help='Use or create this character when a witness appears.')
    p.add_argument('--asset-dir', type=Path, help='Folder shared by episodes for reusable assets (default: assets in this project).')
    p.add_argument('--cast-dir', type=Path, help='Shared character folder (default: assets/characters in this project).')
    p.add_argument('--prepare-only', action='store_true', help='Prepare the ensemble timeline, captions and soundtrack for an external Blender render.')
    p.add_argument('--storyboard', action='store_true', help='Render a contact sheet of every ensemble camera setup and stop before full-frame rendering.')
    p.add_argument('--out', type=Path, default=Path('movies'), help='Parent folder for new jobs.')
    return p.parse_args()


def list_assets(options, root):
    if options.list_actions:
        entries = planning.MOTIONS
    elif options.list_prop_kinds:
        entries = set(ensemble.PROP_KINDS.split())
    elif options.list_props:
        entries = {p.stem for d in ("named", "ensemble-named") for p in (root / "props" / d).glob("*.json")}
        if not entries:
            entries = ["(no named props)"]
    elif options.list_cast:
        directory = (options.cast_dir or root / "characters").resolve()
        print(f"Cast folder: {directory}")
        entries = [p.stem for p in directory.glob("*.blend") if p.is_file()] or ["(no saved characters)"]
    else:
        return False
    print("\n".join(sorted(entries)))
    return True


def load_request(job, options, source):
    path = job / "request.json"
    if options.resume:
        if not path.is_file():
            raise ValueError("Use the job folder containing request.json.")
        request = planning.read(path)
    else:
        request = dict(idea=options.idea, seconds=options.seconds, demo=options.demo,
                       generated=source is None, format=2)
        if source:
            for name in ("story.json", "direction.json"):
                shutil.copyfile(source / name, job / name)
            if "loophole" not in planning.read(job / "story.json"):
                request["format"] = 1
    names = request.setdefault("characters", {})
    for role in ("lead", "witness"):
        if getattr(options, role):
            names[role] = getattr(options, role)
    root = Path(options.asset_dir or request.get("asset_root") or ROOT / "assets").resolve()
    override = options.cast_dir or request.get("cast_override") or request.get("cast_directory")
    cast = Path(override or root / "characters").resolve()
    request.update(asset_root=str(root), cast_override=str(cast) if override else None,
                   prop_id=options.prop_id or request.get("prop_id"))
    planning.save(path, request)
    return request, root, cast


def produce(job, options, request, root, cast, script, blender, ffmpeg):
    quality = options.quality
    output = job / quality
    names = request["characters"]
    prop_id = request.get("prop_id")
    preparing = options.storyboard or options.prepare_only
    verify = options.verify or (quality == "final" and not request.get("demo"))
    if request.get("format", 1) != 2:
        if preparing or script:
            raise ValueError("Storyboards, prepared timelines and screenplays need an ensemble plan.")
        from film import legacy
        return legacy.run(job, request, quality, blender, ffmpeg, root, cast, names)

    selections = []
    if script:
        script = screenplay.save_plan(script.resolve(), job / "screenplay")
        selections = [s for line in planning.read(script)["lines"] for s in line["shots"] if "beat" in s]
    reuse = script and options.resume and not preparing and screenplay.available_footage(
        output, selections, ensemble_movie.renderer_version()
    )
    generated = bool(request.get("generated") and not script)
    premise = request.get("idea")
    folder = job
    for attempt in range(3):
        if not reuse:
            path, model = ensemble_movie.named_model(root, prop_id) if prop_id else (None, None)
            story, design = ensemble.plan(folder, premise, request["seconds"], names, prop_id, model)
            if prop_id:
                ensemble_movie.bind_model(path, model, prop_id, design)
                planning.check(design, ensemble.DIRECTION)
                ensemble.check_direction(design, story)
                planning.save(folder / "direction.json", design)
            print(story["title"], flush=True)
            movie = stage_repair.render(
                folder, story, design, quality, blender, ffmpeg, root, cast, names,
                options.storyboard, options.prepare_only or bool(script and not selections and not preparing),
                generated=generated,
            )
            if preparing:
                return movie
        if script:
            movie = screenplay.render(script, output, output / "screened", root, ffmpeg, blender)
        if not verify:
            print(f"Review copy: {movie}")
            return movie
        try:
            approved = visual_review.require_release(movie, ffmpeg, root)
            print(f"Reviewed movie: {approved}")
            return approved
        except visual_review.RevisionNeeded as error:
            if not generated or attempt == 2:
                raise
            # Keep the recorded story when only the staging failed.
            if error.review and not error.review["story_issues"] and error.failed:
                stage_repair.repair_review(folder, story, planning.read(folder / "direction.json"), error.failed)
                continue
            premise = (
                f"{request.get('idea') or story['title']}\nKeep the premise, characters and plot. "
                f"Repair the following viewer findings.\n{error}\n"
                + json.dumps((error.review or {}).get("priority_fixes", []))
                + "\nPrevious episode: " + json.dumps(story, ensure_ascii=False)
            )
            folder = job / f"revision-{attempt + 1}-{assets.digest(premise)[:16]}"
            folder.mkdir(exist_ok=True)


def main():
    options = args()
    if list_assets(options, (options.asset_dir or ROOT / "assets").resolve()):
        return
    if not 12 <= options.seconds <= 180:
        raise ValueError("--seconds must be between 12 and 180.")
    if options.prepare_only and options.storyboard:
        raise ValueError("Choose either a camera storyboard or a prepared render timeline.")
    if options.screenplay and (options.storyboard or options.prepare_only):
        raise ValueError("A screenplay edit needs rendered shot footage.")
    if options.idea and (options.resume or options.demo or options.from_plan):
        raise ValueError("Use --idea on a new generated movie.")
    blender, ffmpeg = locate("blender"), locate("ffmpeg")
    source = options.from_plan
    if options.demo:
        source = ROOT / "example" if options.prop_id else ROOT / "example/last-clap"
    if options.resume:
        job = options.resume.resolve()
        if not job.is_dir():
            raise ValueError("Use the job folder containing request.json.")
    else:
        job = (options.out / (datetime.now().strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3))).resolve()
        job.mkdir(parents=True)
    print(f"Job: {job}", flush=True)
    with job_lock(job):
        request, root, cast = load_request(job, options, source)
        saved = (source or job / "screenplay") / "screenplay.json"
        script = options.screenplay or (saved if saved.is_file() else None)
        return produce(job, options, request, root, cast, script, blender, ffmpeg)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError, subprocess.CalledProcessError, StopIteration) as exc:
        sys.exit(f"Movie generation stopped: {exc}")
