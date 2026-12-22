# ScopeSense

**EE 471 · Özgür Şentürk and Berkay Avcı**

ScopeSense is an AI-assisted lab assistant for our electronics labs. It holds all eight EE315 experiments and the RC lab: 33 practice circuits and a mock exam. You do the lab in the order of a real one. Answer the prelab questions, study the circuit with the tutor, try it, measure, type your readings and get them checked, then hand in one report. A tutor with a voice sits under every page. It explains, changes parts when you ask, operates an oscilloscope, and tells you what you probably did wrong when a reading does not fit.

## Run on this PC

1. Double-click **Start ScopeSense.cmd**. It opens [127.0.0.1:8471](http://127.0.0.1:8471/). Everything runs on this computer. If an older copy is still running, it is closed first.
2. Sign in as **student** or **instructor**. The password is **Scope471!** for both. These public demo accounts are for local testing.
3. For Android, install **ScopeSense.apk** on a test device. With USB debugging enabled and this computer authorized, run **Connect Android.cmd**. It forwards port 8471 for the current USB connection. The phone app still uses its older screens.

The launcher uses the Python environment, SQLite file, ngspice executable, JDK, SDK, Gradle cache, Ollama and Vosk models in **%LOCALAPPDATA%\ScopeSense**. The first start with this version makes one copy of the database, **scope-before-course.sqlite3**, before it adds the course labs. It does not need Docker, a cloud account or a paid API.

## Practice and Exam

| | Practice | Exam |
| --- | --- | --- |
| Questions | Checked at once. Two hints, then the solution. | Saved. One hint, no solution. |
| Readings | Checked at once. A wrong one gets its likely cause, like "That looks like half of the swing." | Saved. Three attempts. Nothing about right or wrong. |
| Expected values | On request | Hidden until the instructor releases the results |
| Tutor | Full help, Study sessions, scope and games | One conceptual hint |
| End | A PDF report for the whole lab | Hand in once, then it is closed |

The server enforces the exam rules, not the page. While an exam is open, a circuit with the same part values is closed for practice.

The **instructor** page lists every lab. **Build an exam** takes one sentence, like "four circuits, rectifiers and one amplifier", or your own choice from the list. Each circuit gets new standard part values, ngspice computes the new answers, and practice stays open. **See the class** shows each student and the most missed reading, and **Release the results** opens the expected values.

## Study

Every circuit has a **Study** page, a session of about five minutes:

1. **Fix** a reading that was wrong, if there is one.
2. **Watch** the lesson. The circuit moves while the tutor talks, and it asks one question on the way.
3. **Predict** a change by drawing the new output. ngspice draws the real one on top.
4. **Explain** the circuit back, out loud or typed. The tutor listens for two ideas.
5. One question **alone**, with new values and no help.

The home screen suggests sessions from your own wrong readings and from ideas that were missing last time. With Gemini, the last three questions are written for you. It can only choose changes that ngspice has already run, and every question that fails a check is replaced by ours. Without a model the written session always works.

## Try it

| Step | Do | What you should see |
| --- | --- | --- |
| Prelab | **Experiment 2, Zener regulator, Prelab**. Type 0.036, then 15m. | A hint after the wrong answer, then "right". |
| Try | Say or type "double RL", then "why?". | A new ngspice run, and the reason. |
| Measure | Type 4.65, 0.19 and 36 in the first three rows. | Right. Half of the swing. Ten times off, check the probe. |
| Study | Go back to the home screen and choose **Fix it**. | A session that starts with your own mistake. |
| Scope | Open the **RC low-pass filter, Scope**. "Set it up for me", then "measure the delay". | The tutor turns the knobs and reads about 89 µs off the cursors. |
| Photo or file | **Measure, Use a photo** with **examples/scope.png** (0.5 V, 0.5 ms), or a CSV file from **examples**. | The rows are filled in. Check them yourself. |
| Report | Write two sentences, then **Download the report (PDF)**. | Readings, errors, plots and your text for the whole lab. |
| Exam | Open the **Mock exam**. | Four circuits, nothing given away. |
| Instructor | Sign in as **instructor**, **Build an exam**. | Circuits, new values and their simulated answers. |

How the tutor works, what is simulated and what is not: [docs/bench.md](docs/bench.md).

## Read a new handout (experimental, not on the screen)

The course has all its circuits already, so the PDF reader is no longer part of the normal screens. The code and its tests are still here.

1. Sign in as an instructor and open [/classic/?import=1](http://127.0.0.1:8471/classic/?import=1), then **New experiment → Import whole handout**. Use a PDF with 1–50 pages, up to 12 MB.
2. Choose **Offline** for printed SPICE rows and supported BJT label layouts. **Local vision** adds up to six likely figure pages using Ollama. **Reviewed examples** only loads known editions. **Gemini** sends the whole file to Google after confirmation and may incur charges. Only use documents you have permission to share.
3. Select a file. You can leave the review and choose **Resume** from New experiment in the same tab. A recent import can be reused for ten minutes on the same server. Reopen the same file to restore page previews after a browser reload.
4. Review **Lab steps** and click **View p.** to inspect a diagram. Enter requested values, verify the drive and probe, and use **Correct wiring and drive** or **Apply & simulate locally**. These actions use local ngspice. Compare each setting with the document. A successful simulation can still contain a wiring error.
5. Select the circuits you accept and click **Create selected drafts**. The review shows a confirmation. Open **All experiments** to edit a draft and confirm the wiring before publication. Students see published experiments only.

See [trials on five public handouts](docs/handout-trials.md) for measured timings and failures.

## Scope and limits

- A source line has a DC value. Frequency and sine peak are separate controls. Use SPICE suffixes, including **meg** for mega and **m** for milli. Only the component subset R, L, C, V, I, D, Q, M and E is parsed. Arbitrary SPICE commands, includes and subcircuits are rejected. Models are defined in lab/spice.py. Labelled nodes connect electrically in the general drawing. Simple divider layouts use explicit wires. The ASC reader handles the bundled symbols, rotations, labels and wires. It does not reproduce arbitrary LTspice projects or custom models.
- The approved reference uses the selected output node. The AC sweep is normalized to a unit AC stimulus. The transient calculation samples the last four of twelve drive periods. Very slow settling circuits may need a longer run. RMS includes DC. Phase is relative to a sine at the start of the capture, so an unsynchronized capture does not establish transfer phase. THD uses up to ten harmonics, and noise is residual RMS. The classifier is intended for near-sinusoidal references.
- A relative tolerance defines the green band. The yellow band extends to 1.5 times that limit. Optional absolute tolerances prevent division near zero. A zero reference has no percentage error.
- The single-page reader can include neighboring pages. Whole-handout modes are described above. OCR values and numeric answers require review. OpenCV works best on a cropped, high-contrast screen. The optional YOLO and wire path is experimental. It only returns a second proposal on unambiguous, axis-aligned diagrams with distinct two-terminal component types. It borrows names and values from the transcript. The wire path cannot decide arbitrary crossings or polarity.
- Numeric pre-lab answers and hints are instructor-controlled. Language model explanations can be wrong. The local assistant uses a Python tool dispatcher and lexical page retrieval. The experimental models have not been validated on real laboratory data. This build has no live classroom, CGHD, Neamen or user-study accuracy claims.

See [development and verification](docs/development.md) for the architecture, test commands, API, optional integrations and rebuild steps.
