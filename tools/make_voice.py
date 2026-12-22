"""Record the tutor's fixed lines once, offline, with the open Kokoro voice (Apache 2.0).

    python tools/make_voice.py MODEL.onnx VOICES.bin

Only needed after editing lab/tutor/lessons.py. Needs kokoro-onnx, soundfile, ffmpeg and ngspice.
The app plays the finished files. It does not need Kokoro to run.
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "scope.settings")
OUT = ROOT / "lab/static/bench/voice"


def main(model, voices):
    import django
    import soundfile
    from kokoro_onnx import Kokoro

    django.setup()
    from lab.tutor.lessons import speakers, spoken_lines, starting_lines
    from lab.tutor.speech import aloud, digest

    OUT.mkdir(parents=True, exist_ok=True)
    index_file = OUT / "index.json"
    index = json.loads(index_file.read_text()) if index_file.exists() else {}
    voice = Kokoro(model, voices)
    lines, cast = {**spoken_lines(), **starting_lines()}, speakers()
    voices_by_name = {"Mia": "bf_emma", "Leo": "am_michael"}
    for name, text in lines.items():
        fingerprint = digest(text)
        target = OUT / f"{name}.mp3"
        if index.get(name, {}).get("text") == fingerprint and target.exists():
            continue
        samples, rate = voice.create(aloud(text), voice=(who := voices_by_name.get(cast.get(name), "af_heart")), speed=1.04 if name in cast else 0.98, lang="en-gb" if who.startswith("b") else "en-us")
        with tempfile.NamedTemporaryFile(suffix=".wav") as wav:
            soundfile.write(wav.name, samples, rate)
            subprocess.run(
                ["ffmpeg", "-loglevel", "error", "-y", "-i", wav.name, "-ac", "1", "-b:a", "32k", str(target)],
                check=True,
            )
        index[name] = {"text": fingerprint, "seconds": round(len(samples) / rate, 2)}
        index_file.write_text(json.dumps(index, indent=0, sort_keys=True) + "\n")
        print(name, index[name]["seconds"], flush=True)
    for old in set(index) - set(lines):
        index.pop(old)
        (OUT / f"{old}.mp3").unlink(missing_ok=True)
    index_file.write_text(json.dumps(index, indent=0, sort_keys=True) + "\n")


if __name__ == "__main__":
    main(*sys.argv[1:3])
