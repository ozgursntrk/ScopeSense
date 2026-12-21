"""Start the student bench on this computer: python bench.py

Its own database, so nothing in the older ScopeSense data is touched. Port 8475.
"""

import os
import socket
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOME = Path.home() / "AppData/Local/ScopeSense"
PORT = 8475
URL = f"http://127.0.0.1:{PORT}/"


def listening(port):
    with socket.socket() as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", port)) == 0


def prepare():
    for stream in (sys.stdout, sys.stderr):  # a Turkish Windows console cannot print every symbol
        stream.reconfigure(encoding="utf-8", errors="replace")
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "scope.settings")
    os.environ.setdefault("SCOPE_HOME", str(HOME / "bench" if os.name == "nt" else ROOT / "tmp/bench"))
    os.environ.setdefault("SCOPE_LIVE_STATIC", "1")
    if (HOME / "ngspice_fftw.exe").exists():
        os.environ.setdefault("NGSPICE", str(HOME / "ngspice_fftw.exe"))
    keys = next((d / ".env" for d in (ROOT, *list(ROOT.parents)[:3]) if (d / ".env").exists()), None)
    if keys:
        os.environ.setdefault("SCOPE_ENV_FILE", str(keys))
    if (HOME / "ollama/ollama.exe").exists() and not listening(11439):
        env = {**os.environ, "OLLAMA_MODELS": str(HOME / "models"), "OLLAMA_HOST": "127.0.0.1:11439"}
        subprocess.Popen(
            [str(HOME / "ollama/ollama.exe"), "serve"],
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    import django

    django.setup()


def status():
    from importlib.util import find_spec

    from lab.spice import SpiceRunner
    from lab.tutor import brains, speech

    exe = Path(SpiceRunner().exe)
    rows = [
        ("ngspice", exe.exists(), str(exe)),
        ("Gemini", brains.GEMINI.ready(), f"up to {brains.GEMINI.limit} calls a day" if brains.GEMINI.ready() else "off, or no key, or today's limit is used up"),
        ("Qwen (Ollama)", listening(11439), "port 11439"),
        ("Vosk listening", find_spec("vosk") is not None, "works offline"),
        ("Natural voice for new sentences", speech.can_speak(), "optional: Install natural voice.cmd"),
        ("PyTorch game", find_spec("torch") is not None, "Beat the neural net"),
    ]  # fmt: skip
    for name, on, note in rows:
        print(f"  {'yes' if on else 'no ':4}{name}  ({note})")


def main():
    if listening(PORT):
        print("The bench is already running. Opening it.")
        webbrowser.open(URL)
        return
    prepare()
    from django.core.management import call_command
    from waitress import serve

    from lab.tutor import brains
    from scope.wsgi import application

    call_command("migrate", interactive=False, verbosity=0)
    with open(os.devnull, "w", encoding="utf-8") as quiet:
        call_command("demo", stdout=quiet)
    print("\nScopeSense bench\n")
    status()
    print(f"\nOpen {URL}\nSign in as student with password Scope471!\nClose this window to stop.\n", flush=True)
    threading.Thread(target=brains.QWEN.warm, daemon=True).start()
    if "--no-browser" not in sys.argv:
        threading.Timer(1.5, webbrowser.open, args=(URL,)).start()
    serve(application, host="127.0.0.1", port=PORT, threads=8, max_request_body_size=14 * 1024 * 1024)


if __name__ == "__main__":
    main()
