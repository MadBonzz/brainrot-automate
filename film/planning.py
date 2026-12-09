"""The single provider boundary. All creative decisions go through generate()."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from .performances import read_motions


def obj(**fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def arr(items):
    return {"type": "array", "items": items}


def choices(values):
    return {"type": "string", "enum": values.split()}


MOTIONS = read_motions()

S = {"type": "string"}
N = {"type": "number"}
I = {"type": "integer"}
COLOR = choices("navy teal mint gold rust red cream charcoal lavender blue brown coral marigold peacock raspberry cobalt seafoam violet")
PERFORMANCE = choices(" ".join(MOTIONS))


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def save(path, value):
    """Publish a complete checkpoint even if a worker stops during a write."""
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        draft = Path(folder) / path.name
        draft.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")
        draft.replace(path)


def check(value, schema, field="result"):
    typ = schema["type"]
    good = {"string": isinstance(value, str), "boolean": type(value) is bool, "number": type(value) in (int, float),
            "integer": type(value) is int, "array": isinstance(value, list), "object": isinstance(value, dict)}
    if not good[typ] or ("enum" in schema and value not in schema["enum"]):
        raise ValueError(f"Invalid {field}: {value!r}")
    if typ == "object":
        if not set(schema["required"]) <= set(value) <= set(schema["properties"]):
            raise ValueError(f"Wrong fields at {field}")
        for key in value:
            check(value[key], schema["properties"][key], f"{field}.{key}")
    if typ == "array":
        for i, item in enumerate(value):
            check(item, schema["items"], f"{field}[{i}]")


def provider_schema(schema):
    """Existing files may omit new direction fields. Request all of them in strict CLI output."""
    if schema['type'] == 'object':
        return obj(**{key: provider_schema(value) for key, value in schema['properties'].items() if not value.get('readOnly')})
    if schema['type'] == 'array':
        return arr(provider_schema(schema['items']))
    return schema


def generate(prompt, schema, job, images=()):
    """Swap this function for a local model when desired. Return parsed JSON."""
    exe = shutil.which("codex")
    if not exe:
        raise RuntimeError("Install @openai/codex and run codex login in this terminal.")
    with tempfile.TemporaryDirectory(dir=job) as temp:
        work = Path(temp).resolve()
        fmt, result = work / "schema.json", work / "result.json"
        save(fmt, provider_schema(schema))
        cmd = [exe, "exec", "-c", 'model_provider="openai"', "-c", "project_doc_max_bytes=0", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only", "--output-schema",
               str(fmt), "-o", str(result)]
        for image in images:
            cmd.extend(["--image", str(Path(image).resolve())])
        cmd.append("-")
        env = os.environ.copy()
        for key in ("OPENAI_API_KEY", "CODEX_API_KEY"):
            env.pop(key, None)
        status = subprocess.run([exe, "login", "status"], env=env, capture_output=True, encoding="utf8", errors="replace")
        if status.returncode or not re.search(r"logged in (?:using|with) chatgpt", status.stdout + status.stderr, re.I):
            raise RuntimeError("Run codex login and choose Sign in with ChatGPT before generating a movie.")
        # On Windows npm may provide codex.cmd. All user-authored text travels via stdin.
        proc = subprocess.run(cmd, input=prompt, encoding="utf8", errors="replace",
                              cwd=work, env=env, capture_output=True)
        if proc.returncode or not result.exists():
            detail = (proc.stderr or proc.stdout).strip().splitlines()
            raise RuntimeError("Codex generation failed. The CLI reported:\n"
                               + "\n".join(detail[-8:]))
        return json.loads(result.read_text(encoding="utf-8-sig"))


def spoken_words(text):
    return " ".join(re.findall(r"[\w']+", text.casefold().replace("’", "'")))


def check_narration(passages):
    lines = set()
    sentences = set()
    for label, text in passages:
        phrase = spoken_words(text)
        if not phrase or phrase in lines:
            raise ValueError(f"Empty or repeated spoken line at {label}")
        lines.add(phrase)
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            phrase = spoken_words(sentence)
            if len(phrase.split()) < 5:
                continue
            if phrase in sentences:
                raise ValueError(f"Repeated sentence at {label}: {sentence}")
            sentences.add(phrase)


def stage(job, name, schema, prompt, validate=None, fixed=None, attempts=2, images=()):
    """Validate cached and fresh responses identically. Omit name for an uncached draft."""
    fixed = fixed or {}
    generated_schema = schema
    if fixed:
        generated_schema = obj(**{k: v for k, v in schema["properties"].items() if k not in fixed})
    target = job / (name + ".json") if name else None

    def checked(value):
        if fixed:
            value.update(fixed)
        check(value, schema)
        if validate:
            validate(value)
        return value

    if target and target.exists():
        return checked(read(target))
    instruction = prompt
    for attempt in range(attempts):
        value = None
        try:
            value = generate(instruction, generated_schema, job, images=images)
            checked(value)
        except ValueError as exc:
            if attempt + 1 == attempts:
                raise
            instruction = prompt + "\nCorrect this validation error: " + str(exc)
            if attempts > 2 and value is not None:
                instruction += "\nRejected proposal: " + json.dumps(value, ensure_ascii=False)
            continue
        if target:
            save(target, value)
        return value
