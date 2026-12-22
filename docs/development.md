# Development and verification

## Components

The Flutter app and browser communicate with a Django REST API using short-lived JWT access tokens. The instructor role belongs to Django staff accounts. Students can only open published experiments. Student state is isolated by account and experiment. Issued lab revisions with sessions are preserved when an instructor publishes a new version. The seven-day summary counts all measurement attempts. The class table counts the latest result per student and measurement.

The local edition runs Python modules inside one API process. ngspice and LTspice run in separate temporary working directories. Only validated component records enter their generated control decks. The bundled ASC helper interprets wires as connections and ignores simulator commands in uploaded files. Ollama is a separate process on loopback port 11439. No agent is permitted to run generated shell commands.

The API route list is in [openapi.yaml](openapi.yaml). Requests use JSON except for uploads, which use a multipart **file** field. For **trace** include an **options** JSON string with at least **vdiv** and **sdiv** in SI units. Each file is limited to 12 MB. Questions and measurements use zero-based row indices. The current local configuration stores submitted readings, the latest analysis, notes and progress in SQLite. Uploaded images are processed in memory. Extracted handout text is stored when approved or saved.

## Checks on the installed PC

Run these commands in PowerShell from the repository root.

~~~powershell
$base = "$env:LOCALAPPDATA\ScopeSense"
$py = "$base\venv\Scripts\python.exe"
& $py manage.py check
& $py manage.py test
& $py -m ruff check .
& $py -m lab.ltspice examples/RC.asc
& $py manage.py weekly
~~~

The LTspice helper writes **examples/RC.lt.csv**. Use **tools/build-android.ps1** to repeat Flutter analysis, tests, release compilation and signature verification. The installed Flutter executable must be on PATH. Android API 36, Java 21 and the NDK are installed locally for this project. The APK is for demonstration. The flutter_tts plugin issued a future Kotlin Gradle compatibility warning during this build.

## Recreate the core elsewhere

Use Python 3.12 and install the packages in requirements.txt. Put the [ngspice executable](https://ngspice.sourceforge.io/download.html) on PATH or set NGSPICE in a local .env. For Windows, keep the runtime DLLs with the executable. Set SCOPE_HOME to a writable directory outside the repository for the database and local speech model. For the optional ML modules also install a compatible PyTorch and torchvision pair, Ultralytics and Vosk from requirements-ml.txt. Choose CPU wheels on machines without a compatible accelerator. The installed PC uses CPU PyTorch and GPU Ollama.

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py demo
.\.venv\Scripts\python.exe manage.py manuals
.\.venv\Scripts\python.exe -m waitress --listen=127.0.0.1:8471 scope.wsgi:application
~~~

The instructor and student accounts are created once. Change their passwords with Django's changepassword command before any wider use. Additional students can be created through Django's user manager. Keep the server on loopback for this demo. The local launcher generates a fresh signing secret at startup unless DJANGO_SECRET_KEY is set.

For local image reading and explanations, install [Ollama](https://ollama.com/) and pull **qwen3-vl:4b-instruct**. Point OLLAMA_URL to the local service. For English speech recognition put **vosk-model-small-en-us-0.15** from [Vosk](https://alphacephei.com/vosk/models) under SCOPE_HOME. The browser requests microphone access only when recording. The local browser reader uses an installed English voice. Mobile text-to-speech uses the Android voice engine. No physical microphone or handset was used for the desktop tests.

## Synthetic experiments

- **python -m examples.generate** regenerates the sample handout, CSV files and synthetic scope screenshot. The oscillator in the synthetic CSV uses the simulated RC magnitude and phase, so comparing these files to the same ngspice reference demonstrates the pipeline only.
- **python -m lab.classifier** fits the 1D CNN and replaces lab/faults.pt. Training uses 7,200 generated windows and a separate seed for 1,200 evaluation windows across six balanced labels. The synthetic holdout produced 1,200 correct predictions. Both sets share the same signal generator. Confidence is an uncalibrated softmax score. Independent diagnostic rules handle amplitude mismatches, unusual references and short captures.
- **python -m lab.detector** trains the original seven-class detector from scratch. **python -m lab.augment** fine-tunes on horizontal and vertical circuits. It writes tmp/mixed/candidate.pt. Check a candidate before replacing lab/symbols.pt. The second run used 328 training sheets and 37 validation sheets. Final-epoch synthetic mAP at IoU 0.50 was 0.924. The sample handout was used during design and is not an independent test. On this sheet, YOLO found the capacitor and voltage source. An OpenCV zigzag detector found the resistor. The wire graph matched the three component rows. Different orientations, real schematics, repeated component types and wire crossings need further evaluation.
- The example display reads 1.69 Vpp at 1 kHz. The extracted trace measured about 1.6971 Vpp and 999.1 Hz. The RC waveform comparison across the installed engines produced a difference of 0.404 mV RMS. No values here are physical measurements.

## Optional services

The Windows launcher uses SQLite. The optional **docker compose up --build** configuration serves a separate PostgreSQL-backed core on 127.0.0.1:8472. The container does not bundle the Windows LTspice engine, speech models, PyTorch or Ollama. Use a reachable local DOCKER_OLLAMA_URL to add model access. Docker Compose configuration was checked. The container was not started. The optional Cog entry point and GitHub Actions check definitions were prepared locally. GitHub Actions runs the API tests and Android checks on pushes and pull requests. No cloud deployment, automatic delivery or scheduler is required.

Whole-handout import uses an instructor-only job in the single Waitress process. Two workers share a bounded queue, with at most two active imports per teacher and four active overall. Up to twelve jobs are retained. Completed results expire after ten minutes and are pruned on access. Restarting the process drops this memory cache. Multiple independent processes would need shared job storage. Uploads are processed in memory and local preview requests render only the requested page. Saved drafts include extracted text.

To opt in to full-file Gemini import set ENABLE_GEMINI=1 and GEMINI_API_KEY locally. GEMINI_HANDOUT_MODEL defaults to gemini-3.1-flash-lite. GEMINI_MODEL controls the separate page reader. A fresh whole-file read makes one provider request with a 110 s read timeout and no automatic retry. The browser polls progress separately. Filling missing values, correcting wiring and previewing pages require no model calls. Use only documents approved for the selected service. See [handout trials](handout-trials.md).

Copy .env.example to .env only when you want to configure optional outbound services. Azure requires ENABLE_AZURE=1 and speech region/key. This sends voice audio and browser synthesis text to Azure. Telegram summary delivery requires ENABLE_TELEGRAM=1, the bot token, the chat ID and an explicit **python manage.py weekly --send** invocation. The default weekly command only prints counts locally. Both external integrations are disabled and untested. Keep secrets out of source control.

The local design uses direct Python dispatch, Vosk, optional Azure REST and Telegram adapters. The proposal's separate CrewAI, Hermes, cloud VM and per-service container deployment remain outside this local build. Additional evaluation needs real oscilloscope files and diagrams, textbook reference answers and participant feedback.
