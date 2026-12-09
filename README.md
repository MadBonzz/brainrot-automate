# Shortfilm

Turn a premise into a vertical MP4. Codex writes and reviews the story, Blender stages the cast and cameras, and FFmpeg combines the pictures with local narration, captions and sound effects. The default target is 45 seconds. A saved demo runs offline.

## Setup

Use Python 3.10 or newer, Blender 4.3 or compatible, FFmpeg with the ASS subtitle filter, and FFprobe. Put the command-line tools on PATH. Use the official Codex CLI with a ChatGPT login for new stories or visual verification. The core Python runner uses the standard library.

| Platform | Installation notes |
| --- | --- |
| Windows | Install Blender and the Gyan FFmpeg build. Narration uses Windows PowerShell 5.1 and System.Speech. |
| macOS | Install Blender and FFmpeg with libass. With Homebrew, put the bin directory of ffmpeg-full on PATH. Narration uses say. |
| Linux | Install Blender, FFmpeg with the flite filter, and the Flite libraries with the SLT voice. |

From the extracted folder, use `python3` in place of `python` if needed. Try the local setup first.

```sh
python movie.py --demo --quality preview
```

For new episodes, install the CLI with npm if necessary and choose **Sign in with ChatGPT**. The CLI must be able to start a session and write its own state. Its subscription limits apply.

```sh
npm install -g @openai/codex
codex login
codex login status
python movie.py --idea "At our station, every mirror shows the next train." --seconds 45 --quality preview
```

## Review and finish

Each run prints its job folder under `movies/`. Keep the folder to resume. Replace JOB below with that folder's path.

```sh
python movie.py --resume JOB --quality preview --verify
python movie.py --resume JOB --quality final
```

The current renderer uses 30 fps. Preview is 432 × 768, review is 720 × 1280, and final is 1080 × 1920. Open `screening.html` beside the MP4 to replay each narration interval. Screenplay edits go under the quality folder's `screened/` directory.

Final ensemble movies require review by default, except the demo. Add `--verify` to request it on a preview, review copy or demo. The agent checks narration, observes decoded pictures with captions masked and evaluates each spoken clause. Unapproved exports stay as `review-candidate.mp4`. Inspect `model-visual-review.json` when available. Sampled frames can miss a quick action, so check the encoded movie in motion.

For an automatically written film, visual failures trigger targeted staging changes. Story failures return to the writer. The agent allows two revision rounds. Supplied plans and explicit screenplays remain under your control.

## Reuse assets and plans

```sh
python movie.py --idea "The ticket in my pocket keeps changing." --lead mira --witness jo --prop-id pass01
python movie.py --list-cast
python movie.py --list-props
python movie.py --list-prop-kinds
python movie.py --list-actions
python movie.py --from-plan example/last-clap --quality review --storyboard
```

Keep `assets/` across upgrades or point `--asset-dir` at your existing folder. Named characters and props reuse their designs. Compatible shot clips and voices are cached. Motion recipes live under `film/presets/`.

Use `--from-plan` for a folder with `story.json`, `direction.json` and an optional `screenplay.json`. Use `--storyboard` to inspect camera setups or `--prepare-only` to build the timeline before rendering. Older format-1 plans use an isolated compatibility renderer. New stories use the ensemble pipeline. The model provider boundary is `generate()` in `film/planning.py`.

## Optional reference evaluation

Install Pillow for this workflow. Supply local reference footage and corresponding transcripts you are authorized to use. The runner reads the IDs in `tests/fixtures/reference_holdout.json` or a list supplied with `--list`. For each ID put `ID.mp4` and `ID.txt` in the source directory. Reference media is excluded from the download.

```sh
python -m pip install Pillow
python tools/reference_trial.py source-movies review/reference --quality preview --jobs 1
```

Use `--pickup-rounds 0` for the first cut alone. The default is two attempts per failed interval. Replacements must change the encoded pictures and pass review in context. Check `results.json`, each job's `comparison.json` and the quality folder's `pickup-history.json`. A completed run can still need revision. Use `--dense-source-review` to add six-second observation windows and require release review.

## Development

The [full checkout](https://github.com/MadBonzz/brainrot-automate/tree/clean-agent) includes tests, additional examples, Blender diagnostics and the directing guide in `docs/directing.md`. Run `python -m unittest discover -s tests` from that checkout. Use `python movie.py --help` for all flags.
