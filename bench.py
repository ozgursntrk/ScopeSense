"""Start ScopeSense on this computer: python bench.py

Its own database, so nothing in the older ScopeSense data is touched. Port 8475.
"""

import faulthandler
import hashlib
import os
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOME = Path.home() / "AppData/Local/ScopeSense"
PORT = 8475
URL = f"http://127.0.0.1:{PORT}/"
LOG = ROOT / "tmp/start.log"  # what happened at the last start, kept out of Git


class Both:
    """Prints to the window and to the log, so a window that closes too fast still leaves a trace."""

    def __init__(self, screen, file):
        self.screen, self.file = screen, file

    def write(self, text):
        self.file.write(text)
        self.file.flush()
        return self.screen.write(text) if self.screen else len(text)

    def flush(self):
        if self.screen:
            self.screen.flush()

    def __getattr__(self, name):
        return getattr(self.screen, name)


def edition():
    """A fingerprint of this folder's Python code, to notice an older copy that is still running."""
    mark = hashlib.sha1(str(ROOT).lower().encode())
    for file in sorted([ROOT / "bench.py", *ROOT.glob("lab/**/*.py"), *ROOT.glob("scope/*.py")]):
        mark.update(file.read_bytes())
    return mark.hexdigest()[:12]


def answering():
    """The edition that answers on our port, "older" if it has none, or "" if it is not ScopeSense."""
    try:
        with urllib.request.urlopen(URL, timeout=4) as page:
            ours = b"/static/bench/app.js" in page.read()
            return (page.headers.get("X-ScopeSense") or "older") if ours else ""
    except OSError:
        return ""


def signed(application, mark):
    """The same app, with its edition in every answer."""

    def wrapped(environ, start_response):
        def start(status, headers, *rest):
            return start_response(status, [*headers, ("X-ScopeSense", mark)], *rest)

        return application(environ, start)

    return wrapped


def open_when_ready():
    for _ in range(240):
        if answering():
            print(f"Ready. Your browser opens {URL} now.\nIf it does not, copy that address into Chrome.", flush=True)
            webbrowser.open(URL)
            return
        time.sleep(0.25)
    print("The server started, but the page does not answer.", flush=True)


def listening(port):
    with socket.socket() as s:
        s.settimeout(0.4)
        return s.connect_ex(("127.0.0.1", port)) == 0


def prepare():
    for stream in (sys.stdout, sys.stderr):  # a Turkish Windows console cannot print every symbol
        if hasattr(stream, "reconfigure"):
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
    print(f"ScopeSense, new version. Starting, {datetime.now():%d.%m.%Y %H:%M:%S}\n", flush=True)
    if listening(PORT):
        there = answering()
        if not there:
            print(f"Another program already uses port {PORT}. Close it and start again.")
            return
        if there != edition():
            print("An older copy of ScopeSense is still running.\nClose its black window, then start this again.")
            return
        print(f"It is already running in another window. Opening {URL}")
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
    print("\nWhat is switched on\n")
    status()
    print(f"\nOpen {URL}\nSign in as student with password Scope471!\nClose this window to stop.\n", flush=True)
    threading.Thread(target=brains.QWEN.warm, daemon=True).start()
    if "--no-browser" not in sys.argv:
        threading.Thread(target=open_when_ready, daemon=True).start()
    serve(signed(application, edition()), host="127.0.0.1", port=PORT, threads=8, max_request_body_size=14 * 1024 * 1024)


if __name__ == "__main__":
    LOG.parent.mkdir(exist_ok=True)
    with open(LOG, "w", encoding="utf-8") as log:
        faulthandler.enable(log)
        for stream in (sys.stdout, sys.stderr):
            if stream:
                stream.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout, sys.stderr = Both(sys.stdout, log), Both(sys.stderr, log)
        try:
            main()
        except KeyboardInterrupt:
            print("Stopped.")
        except BaseException:
            traceback.print_exc()
            sys.exit(1)
