"""Give the tutor one natural voice for new sentences, offline. Downloads about 100 MB once.

The recorded lessons already use this voice. Without it, new sentences use the browser's voice.
"""

import os
import shutil
import subprocess
import sys
import urllib.request
from hashlib import sha256
from pathlib import Path

URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx"
SHA = "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb"
SIZE = 92_361_271
FOLDER = (
    Path.home() / "AppData/Local/ScopeSense"
    if os.name == "nt"
    else Path(__file__).resolve().parent.parent / "tmp"
) / "kokoro"


def main():
    subprocess.run([sys.executable, "-m", "pip", "install", "kokoro-onnx"], check=True)
    FOLDER.mkdir(parents=True, exist_ok=True)
    target, part = FOLDER / "kokoro-v1.0.int8.onnx", FOLDER / "download.part"
    if not target.exists():
        digest, got = sha256(), 0
        with urllib.request.urlopen(URL) as r, part.open("wb") as f:
            while block := r.read(1 << 20):
                f.write(block)
                digest.update(block)
                got += len(block)
                print(f"\r{100 * got // SIZE}%", end="", flush=True)
        print()
        if digest.hexdigest() != SHA:
            part.unlink()
            sys.exit("The download was damaged. Run this again.")
        part.replace(target)
    shutil.copy(Path(__file__).parent / "voice/af_heart.npz", FOLDER / "voices.bin")
    print("Done. Restart the bench.")


if __name__ == "__main__":
    main()
