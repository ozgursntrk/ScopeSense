# ScopeSense

**EE 471 · Özgür Şentürk and Berkay Avcı**

ScopeSense is a talking electronics lab. Pick a circuit and the tutor draws it, explains it out loud and runs it. Change a part by voice, become the signal with your own hand, send your voice through a filter, watch the tutor operate an oscilloscope and repair the settings it broke, catch a hidden fault with two measurements, and take a spoken exam with your lab partner about the numbers you measured.

**Start here:** double-click **Start ScopeSense.cmd**, sign in as **student** with **Scope471!**. See [how the bench works](docs/bench.md).

The rest of this page describes the older app, now at `/classic/`: instructor tools, exams, handout import and the full lab library.

## Run on this PC

1. Double-click **Start Classic.cmd**. The local server and model service use loopback only. If the server is already running the launcher opens it again at [127.0.0.1:8471](http://127.0.0.1:8471/).
2. Select **Student** or **Instructor**. Demo usernames are **student** and **instructor**, with **Scope471!** for both. These public demo accounts are intended for local testing. Sign in again after a restart.
3. For Android, install **ScopeSense.apk** on a test device. With USB debugging enabled and this computer authorized, run **Connect Android.cmd**. It forwards port 8471 for the current USB connection. Use the default address in the app. Disconnecting USB ends forwarding. No inbound firewall rule is required.

The launcher uses the Python environment, SQLite file, ngspice executable, JDK, SDK, Gradle cache, Ollama and Vosk models in **%LOCALAPPDATA%\ScopeSense**. The repository contains the two trained PyTorch models. Starting the Windows app does not require Docker, a cloud account or a paid API. The APK uses Android's development signing key.

## Try the RC experiment

| Step | Action | Expected result |
| --- | --- | --- |
| Prepare | In the instructor workspace, open **New experiment** and select **examples/RC-handout.pdf**. | Review the original next to the circuit. Correct the netlist and numeric answer if needed. |
| Simulate | Choose **Run ngspice & redraw**. Review the values and check the approval box before publishing. | A 1 kΩ and 100 nF low-pass at 1 kHz with 1 V peak produces approximately 1.693 Vpp, −1.445 dB and −32.14°. |
| Pre-lab | As student, open the bundled RC lab. Try a wrong answer and request the three levels of help. | Concept, method and worked solution become available in order. The instructor sees how many steps were opened. |
| Measure | Check 1690 mV, 1.8 V and 2 V in the output swing row. | Inside, borderline and outside. Each attempt is logged. The instructor summary uses only the latest reading. |
| Capture | Upload **examples/scope.png**. Check 0.5 V/div, 0.0005 s/div, yellow trace, 10 × 8 grid and 50% zero line. Select **Extract & compare**. | The overlay shows the trace and reference. A deviation over 12% from the displayed Vpp blocks saving that trace. |
| Diagnose | Upload **normal.csv**, **offset.csv**, **noisy.csv** or **clipping.csv** from examples. | The first two columns contain seconds and volts. Each successful import replaces the current trace. |
| Explore | Add measured gain points in **Circuit & Bode**, then change R1 to 2.2k. | The temporary run gives about 1.172 Vpp. The approved reference stays intact. |
| Cross-check | Export ASC, edit it in LTspice and import it again. Use **Run LTspice** on Windows. | The chart compares the working circuit to the published reference. The numeric RMS error compares both engines on the working circuit. |
| Discuss | Ask where the output probe goes, or ask “What if R1 = 2.2k?” | The assistant uses instrument metrics and local handout excerpts. A component edit triggers a new simulation. |
| Report | Add your interpretation, request feedback and download the draft PDF. | The report contains available readings, errors, plotted data and your text. Missing readings remain pending. |

All bundled examples and test captures are synthetic. The divider has a 5 V bias and a 0.5 V peak ripple. The diode limiter uses a nonlinear model and a 2 V peak input. Its AC sweep is a small-signal result near the bias point.

## Import a new handout

1. Sign in as an instructor. Open **New experiment → Import whole handout**. Use a PDF with 1–50 pages, up to 12 MB.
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
