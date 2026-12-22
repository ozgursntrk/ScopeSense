"""Run the local demo on loopback. Models and the database stay outside OneDrive."""

import os
import socket
import subprocess
import sys
import webbrowser
from pathlib import Path
from threading import Timer

base = Path.home() / "AppData/Local/ScopeSense"
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "scope.settings")
os.environ.update(
    SCOPE_LIVE_STATIC="1",
    OLLAMA_MODELS=str(base / "models"),
    OLLAMA_HOST="127.0.0.1:11439",
    OLLAMA_NO_CLOUD="1",
    YOLO_CONFIG_DIR=str(base / "yolo"),
    YOLO_OFFLINE="true",
)
url = "http://127.0.0.1:8471/classic/"


def active(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


if __name__ == "__main__":
    if not active(11439) and (base / "ollama/ollama.exe").exists():
        subprocess.Popen(
            [str(base / "ollama/ollama.exe"), "serve"],
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    if active(8471):
        print(
            "Port 8471 is already in use by an existing ScopeSense process.\n"
            "If you updated the code, close the older ScopeSense console window first so the new backend loads.\n"
            "Opening",
            url,
            flush=True,
        )
        if "--browser" in sys.argv:
            webbrowser.open(url)
        sys.exit()
    from django.core.management import call_command
    from waitress import serve

    from scope.wsgi import application

    call_command("migrate", interactive=False, verbosity=0)
    call_command("demo")
    print("ScopeSense at", url, "- Ctrl+C to stop.", flush=True)
    if "--browser" in sys.argv:
        Timer(2, webbrowser.open, args=(url,)).start()
    serve(
        application,
        host="127.0.0.1",
        port=8471,
        threads=6,
        max_request_body_size=14 * 1024 * 1024,
    )
