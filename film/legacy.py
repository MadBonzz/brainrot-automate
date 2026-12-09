"""Compatibility for saved format-1 two-character movies and their original render timing."""
from array import array
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess

from . import assets, audio, planning, render_queue, storage
from .performances import motion_end
from .planning import COLOR, I, MOTIONS, N, PERFORMANCE, S, arr, choices, obj, stage
from .prop_timing import next_state, prop_end
from .props import CATALOG

ROOT = Path(__file__).resolve().parents[1]
CAMERAS = planning.read(ROOT / "film/presets/cameras.json")
STORY = obj(title=S, rule=S, planted_clue=S, payoff=S, beats=arr(S))
PIECE = obj(shape=choices("box sphere cylinder cone"), x=N, y=N, z=N, width=N, depth=N, height=N, color=COLOR)
PROP = obj(kind=choices(" ".join(["clock","signal","radio","lantern","custom",*CATALOG])), label=S, color=COLOR, parts=arr(PIECE))
SHOT = obj(beat=I, set=choices("station archive rooftop hallway"), camera=choices(" ".join(CAMERAS)),
           lead=PERFORMANCE, witness=choices("absent "+" ".join(MOTIONS)),
           face=choices("calm worried startled happy"), prop=choices("still pulse turn vanish appear"),
           turn_degrees=N, anchor=S, effect=choices("none knock bell static click rumble"), hold_ms=I)
DESIGN = obj(lead_coat=COLOR, witness_coat=COLOR, location_sign=S, prop=PROP,
             score=choices("suspense wonder quiet"), shots=arr(SHOT))


def story_checks(value):
    if not 3 <= len(value["beats"]) <= 60 or any(not line.strip() for line in value["beats"]):
        raise ValueError("The story needs 3–60 nonempty narration beats.")


def design_checks(value, story):
    expected = list(range(1, len(story["beats"])+1))
    if [s["beat"] for s in value["shots"]] != expected:
        raise ValueError(f"Return exactly one shot per beat, numbered {expected}.")
    def words(text):
        return re.findall(r"[^\W_]+(?:'[^\W_]+)*", text.casefold().replace("’", "'"))
    for shot, line in zip(value["shots"], story["beats"]):
        if len(words(shot["anchor"])) != 1 or words(shot["anchor"])[0] not in words(line):
            raise ValueError(f"Shot {shot['beat']} needs an anchor word from this line: {line}")
        if abs(shot["turn_degrees"]) > 720:
            raise ValueError("Use a rotation within two full turns.")
        if not 0 <= shot["hold_ms"] <= 2000:
            raise ValueError("hold_ms must be 0–2000")
        if shot["camera"] == "witness" and shot["witness"] == "absent":
            raise ValueError("A witness camera needs a visible witness.")
    prop = value["prop"]
    if len(prop["parts"])>30 or (prop["kind"] == "custom" and not prop["parts"]):
        raise ValueError("Custom props require 1–30 primitive parts.")


def plan(job, premise, seconds, characters=None, prop_id=None, saved_prop=None):
    # Only interrupted, pre-ensemble jobs can still need a provider call.
    context = json.dumps(dict(idea=premise, cast=characters, clue=prop_id, prop=saved_prop))
    story = stage(
        job, "story", STORY,
        f"Write an original {seconds}-second first-person story for two actors. Establish a rule, "
        f"test it with a visible clue and show a surprising consequence. One spoken line per beat. {context}",
        story_checks,
    )
    prompt = (
        "Direct one shot per beat in order, starting at 1. Choose one spoken word from each line "
        "as its anchor. Keep cast and prop continuity. Only a turn uses turn_degrees. Keep hold_ms "
        "within 0–2000. For a custom prop give 1–30 parts. Otherwise leave parts empty. "
        f"Request {context}\nStory {json.dumps(story)}"
    )
    fixed = {} if (job / "direction.json").exists() else {"score": "quiet"}
    if saved_prop:
        fixed["prop"] = saved_prop
    design = stage(job, "direction", DESIGN, prompt, lambda d: design_checks(d, story), fixed)
    return story, design


def stage_message(label):
    print(label, flush=True)

def word(text):
    return ''.join(c for c in text.casefold() if c.isalnum() or c in "'’").replace('’', "'")

def render(job, story, design, quality, blender, ffmpeg, asset_root, cast_directory, names):
    width,height,fps={'preview':(360,640,12),'review':(720,1280,24),'final':(1080,1920,24)}[quality]
    target = job/quality
    target.mkdir(exist_ok=True)
    speech = array('h')
    captions = []
    effects = []
    shots = []
    offset = 0
    angle, visible = 0, design['shots'][0]['prop'] != 'appear'
    version = hashlib.sha256((ROOT/'film/animate.py').read_bytes()).hexdigest()
    command = [blender, '-b', '-t', str(min(6, os.cpu_count() or 2)), '-noaudio', '--factory-startup',
               '--python-exit-code', '1', '--python', str(ROOT/'film/animate.py'), '--']
    stage_message('Preparing characters, motion clips, sets and props…')
    library = assets.prepare(job, asset_root, cast_directory, names, design, command, MOTIONS)
    actors, models = library['cast'], library['models']
    engine = subprocess.check_output([blender, '--version'], text=True, errors='replace').splitlines()[0]
    for i, (line, shot) in enumerate(zip(story['beats'], design['shots']), 1):
        raw, timed=audio.narration(line, job, ffmpeg, asset_root)
        stage_message(f'  Voice and timing {i}/{len(design["shots"])}')
        start = offset/fps
        seconds = len(raw)/audio.RATE
        anchor = word(shot['anchor'])
        position = next(t for w, t in timed if anchor in [word(x) for x in re.findall(r"[^\W_]+(?:['’][^\W_]+)*", w)])
        cue = 1+round(position*fps)
        count = max(cue+1, math.ceil((seconds+shot['hold_ms']/1000)*fps), 2)
        playback = [MOTIONS[action] for action in (shot['lead'], shot['witness']) if action != 'absent']
        count = motion_end(cue, count, fps, playback)
        count = prop_end(cue, count, fps, shot['prop'])
        speech.extend(raw)
        samples = round((offset+count)*audio.RATE/fps)-len(speech)
        speech.extend(array('h', [0])*samples)
        if shot['effect'] != 'none':
            effects.append((start+position, shot['effect']))
        for k, (w, t) in enumerate(timed):
            until = timed[k+1][1] if k+1<len(timed) else seconds
            captions.append((start+t, start+until, w, CAMERAS[shot['camera']].get('captions_top', False)))
        used = [actors['lead']['sha256'], models['motions/'+shot['lead']]['sha256'],
                models['sets/'+shot['set']]['sha256'], models['props/clue']['sha256']]
        if shot['witness'] != 'absent':
            used.extend([actors['witness']['sha256'], models['motions/'+shot['witness']]['sha256']])
        screen = {k:shot[k] for k in ('camera','face','lead','witness','prop','turn_degrees')}
        signature = assets.digest([version, engine, screen, count, cue, angle, visible, width, height, fps, used, playback,
                                   design['location_sign'], design['prop']['label'], design['prop']['color'], CAMERAS[shot['camera']]])
        folder = target/'shots'/f'{i:03d}-{signature[:24]}'
        shared = asset_root/'shots'/(signature+'.mp4')
        shots.append(dict(shot=shot, cue=cue, frames=count, angle=angle, visible=visible, folder=str(folder), shared_clip=str(shared)))
        angle, visible = next_state(shot["prop"],angle,visible,shot["turn_degrees"])
        offset += count
    timeline = dict(ffmpeg=ffmpeg, width=width, height=height, fps=fps, design=design, shots=shots, cast=actors,
                    models=models, motions=MOTIONS, cameras=CAMERAS)
    planning.save(target/'timeline.json', timeline)
    audio.make_captions(target/'words.ass', captions)
    audio.soundtrack(target/'mix.wav', speech, effects, asset_root)
    render_shots(target, shots, command, offset, width, height)
    for i, s in enumerate(shots):
        folder = Path(s['folder'])
        if not (folder/'complete').exists():
            raise RuntimeError('Incomplete render: '+str(folder))
        clip = folder/'clip.mp4'
        if not clip.is_file():
            raise RuntimeError('Missing finished clip: '+str(clip))
    # Generated relative names contain only digits and hex, even when the project path has spaces.
    entries = ['file '+(Path(s['folder'])/'clip.mp4').relative_to(target).as_posix() for s in shots]
    (target/'clips.txt').write_text('\n'.join(entries)+'\n', encoding='utf8')
    stage_message('Mixing the voice and foley, and burning captions.')
    audio.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'concat', '-safe', '1', '-i', 'clips.txt',
        '-i', 'mix.wav', '-vf', 'ass=words.ass', '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p',
        '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', 'movie.partial.mp4'], cwd=target)
    dest = target/'movie.mp4'
    (target/'movie.partial.mp4').replace(dest)
    stage_message(f'Finished: {dest}\nDuration: {offset/fps:.1f}s')
    return dest

def render_shots(target, shots, command, frames, width, height):
    logfile = target/'blender.log'
    ready = sum(storage.restore_shot(shot) for shot in shots)
    summary = f'Reused {ready}/{len(shots)} completed shot clips.'
    stage_message(summary)
    if ready == len(shots):
        logfile.write_text(summary+' No frames rendered.\n', encoding='utf8')
        return
    stage_message(f'Finishing {len(shots)} shots, {frames} timeline frames, {width} × {height}.')
    render_queue.render_timeline(target, command, [Path(s["folder"]) / "complete" for s in shots])


def run(job, request, quality, blender, ffmpeg, asset_root, directory, names):
    prop_id = request.get("prop_id")
    prop_path = asset_root / "props/named" / (assets.character_id(prop_id) + ".json") if prop_id else None
    saved = planning.read(prop_path) if prop_path and prop_path.is_file() else None
    story, design = plan(job, request.get("idea"), request["seconds"], names, prop_id, saved)
    if prop_path:
        prop_path.parent.mkdir(parents=True, exist_ok=True)
        with assets.creation_lock(prop_path.parent):
            if prop_path.exists():
                design["prop"] = planning.read(prop_path)
            else:
                planning.save(prop_path, design["prop"])
        planning.check(design, DESIGN)
        design_checks(design, story)
        planning.save(job / "direction.json", design)
    return render(job, story, design, quality, blender, ffmpeg, asset_root, directory, names)
