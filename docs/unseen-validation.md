# Unseen Handout & Oscilloscope Validation Report

*Recorded on 2026-12-20 on branch `feat/validation-ux` · EE 471 ScopeSense*

This document records empirical end-to-end validation on **ten genuinely unseen public university analog electronics laboratory PDFs** (none of which appear in `lab/catalog.py` or `docs/handout-trials.md`) and **six public real oscilloscope photographs** (plus one manual-crop recovery test). All raw PDFs, photos, and JSON outputs remain strictly in the git-ignored `tmp/unseen_validation/` workspace.

---

## 1. Ten Unseen University Handouts Benchmark

- **Authorized cloud quota used:** 10 Gemini requests (`gemini-3.1-flash-lite`, single whole-PDF pass per handout, zero retries).
- **Offline baseline (`local_handout`):** Executed first on all 10 unseen PDFs — **0/10** matched (0.02–0.45 s each), confirming honestly that offline extraction only handles literal printed SPICE decks and narrow BJT label layouts, while arbitrary unseen lab manuals require vision/multimodal parsing.
- **Single-PDF → Single Multi-Section Lab pipeline (`assignments.create_assignment`):** **9/9** successful reads converted cleanly into one grouped multi-section `LabAssignment` draft (retaining incomplete sections with explicit reasons for instructor review).

| Handout | Pages | Size | Time (s) | Steps | Proposals | Simulated Immediately | Need Values/Probes (`?`) | Need Manual Wiring Edit | EE Bias Notes | Multi-Section Lab Created |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| CU Boulder PHYS 3330 · Lab 3 (Filters) | 22 | 8.3 MB | 15.86 | 5 | 4 | **4** | 0 | 0 | 0 | Yes (4 sections) |
| CU Boulder PHYS 3330 · Lab 5 (Op-Amps II) | 15 | 10.5 MB | 57.92 | 4 | 4 | 0 | **4** | 0 | 0 | Yes (4 sections) |
| CU Boulder PHYS 3330 · Lab 7 (Transistors) | 14 | 962 KB | 5.94 | 5 | 5 | 0 | 0 | **5** | 0 | Yes (5 sections) |
| CU Boulder PHYS 3330 · Lab 8 (Discrete Amp) | 16 | 903 KB | 9.58 | 6 | 6 | 0 | **6** | 0 | 0 | Yes (6 sections) |
| UW EE332 · Exp 4 (Multi-Stage Amps) | 11 | 193 KB | 14.01 | 4 | 4 | 0 | 1 | **3** | 0 | Yes (4 sections) |
| UW EE332 · Exp 5 (Feedback Circuits) | 11 | 176 KB | 7.58 | 6 | 6 | **1** | 0 | **5** | 0 | Yes (6 sections) |
| MIT 6.101 · Lab 2 (Analog Electronics) | 16 | 2.3 MB | 10.75 | 8 | 5 | 0 | 1 | **4** | 0 | Yes (5 sections) |
| Utah ECE · Lab 2 | 5 | 43 KB | 6.27 | 5 | 3 | **3** | 0 | 0 | **3** | Yes (3 sections) |
| Utah ECE · Lab 3 | 6 | 47 KB | 24.22 | — | — | — | — | — | — | **FAILED** (incomplete JSON) |
| Kansas EECS 212 · Lab 5 | 9 | 350 KB | 5.94 | 5 | 4 | **4** | 0 | 0 | 0 | Yes (4 sections) |
| **Total (9 succeeded, 1 failed)** | **125** | — | **9.58 s median** | **48** | **41** | **12 / 41 (29.3%)** | **12 / 41 (29.3%)** | **17 / 41 (41.5%)** | **3** | **9 / 10 labs** |

### Honest Analysis of Failures & Manual Review Needs
1. **Complete failure (1/10 — Utah ECE Lab 3):** Gemini returned an incomplete/non-JSON response after 24.22 s. No automatic retry or hallucinated fallback was fabricated; the failure is reported cleanly to the instructor.
2. **Student-designed values preserved as `?` (12/41 proposals):** On CU Boulder Lab 5 (Op-Amps II) and Lab 8 (Discrete Amp), every circuit intentionally asks students to choose resistor/capacitor values. ScopeSense flagged all 10 circuits cleanly with `missing` inputs rather than inventing arbitrary values.
3. **Manual wiring/model edits required (17/41 proposals):** Complex transistor/feedback manuals (CU Lab 7, UW Exp 4–5, MIT 6.101 Lab 2) frequently contain unsupported devices (e.g., JFETs, potentiometers, transformers, function-generator block diagrams) or incomplete pins. All 17 were preserved as incomplete sections inside the single lab draft with explicit warnings so the instructor can inspect the source page, edit locally, and approve each section independently before publication.
4. **Immediate zero-edit simulations (12/41 proposals):** Passive filters (CU Lab 3, Kansas Lab 5) and well-specified single/dual-stage circuits (Utah Lab 2, UW Exp 5) simulated immediately on first pass and rendered clean SVG schematics; Utah Lab 2 also automatically surfaced 3 EE bias-point diagnostic warnings.

---

## 2. Real Oscilloscope Photograph Validation (Upgraded CV Pipeline)

Evaluated with `vision.locate()`, `trace.trace_image()` (spike guard + capture quality confidence score), and `signals.metrics()` on 6 public real oscilloscope photographs from Rigol, Hameg, and Keysight instruments:

| Sample | Detected Style | Measured Vpp (Error) | Measured Freq (Error) | Confidence (Quality) | Outcome |
| --- | --- | --- | --- | --- | --- |
| `rigol_ds1054z.jpg` (Rigol DS1054Z) | `soft-keys` | 5.031 V (**−0.96%**) | 10,071 Hz (**+0.91%**) | 0.999 (**High**) | **PASS** (<1% error) |
| `rigol_se1.jpg` (Rigol DS2072) | `wide` | 4.357 V (**−0.07%**) | 991.13 kHz (**−0.89%**) | 1.000 (**High**) | **PASS** (<1% error) |
| `rigol_se2.jpg` (Rigol DS2072) | `wide` | 2.667 V (**−1.96%**) | 994.26 kHz (**−0.57%**) | 1.000 (**High**) | **PASS** (<2% error) |
| `keysight_dsox4024a.jpg` (manual time crop) | `side-menu` | 11.76 V (**−1.56%**) | 5,987.5 Hz (**−0.21%**) | 0.978 (**High**) | **PASS** (<2% error) |
| `rigol_ds1074z_split.jpg` (Split time/FFT) | `split-spectrum` | — | — | — | **REJECTED** (prompts time-only crop) |
| `hameg_hmo3004.jpg` (Single transition) | `grid` | — | — | — | **REJECTED** (non-repeating waveform) |
| `keysight_dsox4024a.jpg` (Auto full-screen) | `side-menu` | — | — | — | **REJECTED** (multi-trace menu overlap; needs manual crop) |

- **Accepted clear captures (4/4):** Every accepted capture achieved **≤ 1.96% Vpp error** and **≤ 0.91% frequency error** — well inside the proposal target of **< 10% error** — with confidence scores ≥ 0.978.
- **Rejected ambiguous captures (3/3):** Split FFT, single-edge transitions, and cluttered multi-trace screens were cleanly rejected with actionable recovery messages instead of producing false measurements.

---

## 3. Automated Regression & Live Browser E2E Verification

- **Python lint (`ruff check .`):** 0 issues.
- **Django test suite (`python manage.py test --noinput`):** **122/122 tests PASS** (including multi-section assignments, revision preservation, zero-leak Practice/Exam HTTP & PDF audits, 10 analog circuit families, handout extraction & disk cache, and 4-color scope CV pipeline).
- **Flutter client (`flutter analyze`, `flutter test`):** 0 analysis issues, **8/8 tests PASS**.
- **Live Browser E2E Verification (Waitress on loopback `127.0.0.1`):**
  - Multi-section Student & Instructor workflows verified (11/11 steps, 0 JS console errors, screenshot verified).
  - Exam Mode zero-leak UI, Conceptual Hint enforcement, EE BJT Operating Region UI (`Q1 (Q200) · Active · Vbe 0.6681 V · Vce 6.5933 V`), and Instructor Result Release + Help Audit Log verified (8/8 steps, 0 JS console errors, screenshot verified).
  - Fixed Bode plot x-axis label formatting (`kHz` / `MHz`) so high-frequency labels never overlap.

---

## 4. Universal Chunked Gemini 3 Flash & Schematic Pipeline Validation (`feat/universal-pdf-schematics`)

To solve sub-figure omission (`[a]`–`[e]`), node-label rejections (`vin+`/`vin-`), JEDEC model rejections (`1N914`, `2N3904`, `LM394`), variant contamination, and disconnected fallback drawings across *any* unseen multi-experiment handout, the extraction, SPICE, and schematic layers were upgraded universally (zero PDF-specific hardcoding):

- **Model & chunking:** Default handout reader upgraded from single-shot `gemini-3.1-flash-lite` (`thinkingLevel=MINIMAL`) to heading-aligned chunked **`gemini-3-flash-preview`** (`<= 6` pages/chunk, reasoning enabled, `MAX_CIRCUITS=28`, plus optional `Pro` / `Fast` / `OpenAI-compatible` providers).
- **Universal SPICE layer:** Automatic node-name sanitization (`vin+`→`vin_p`, `vin-`→`vin_m`), JEDEC part aliasing (`1N914`→`D1N4148`, `1N400x`→`DRECT`, `2N3904`/`BC547`/`LM394`→`QNPN`, etc., excluding specialty diodes like Zener), lowercase unit suffix parsing (`6.8nf`, `10uf`, `1.5Meg`), ideal op-amp dynamic rail-clipping diagnostics, and `?`-variant isolation.
- **Universal schematic layer:** Removed dead `schemdraw` rectangle fallback; added symmetrical Differential Pair renderer, upgraded Op-Amp/Feedback/Diode renderer with supply rail pins, and added orthogonal net-bus wire routing for arbitrary multi-stage circuits.

| Handout (Chunked `gemini-3-flash-preview`) | Pages | Chunks | Time (s) | Circuits Extracted | Sub-Figures `[a]–[e]` | Simulated Immediately | Student-Design (`?`) Flagged | Need Manual Wiring Edit | `<rect>` Fallback Boxes |
| --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: |
| **MIT 6.101 · Lab 4** (Diff Pair, Op-Amps `3[a]–[e]`, Filters `4[a]–[b]`, Rectifiers `5[a]–[b]`, Push-Pull `5[a]–[b]`, PPG) | 20 | 4 (`1–6`, `7–12`, `13–15`, `16–20`) | 34.30 | **20** *(was 7)* | **100% separated** (`3[a]–[e]` 5/5, `4[a]–[b]` 2/2, `5[a]–[b]` 4/4) | **7** *(Diff Pair 20.9 dB & 40.3 dB, Inv Op-Amp, Follower, Differentiator, Improved Rectifier)* | **11** | **2** *(PPG `6.8nf` fixed right after via `clean_value`)* | **0** |
| **MIT 6.101 · Lab 4 (Re-verified with Batched Visual SPICE Self-Repair)** | 20 | 4 + 1 batched repair | 51.04 | **17** | **100% separated** (`3[a]–[e]`, `4[a]–[b]`, `5[a]–[b]` ×2, Fig 1A, Fig 2B, PPG) | **9** *(incl. auto-repaired Follower & Simple Precision Rectifier, LM6132, PPG)* | **8** *(clean `C1`, zero `CAUTO`)* | **0** | **0** |
| **MIT 6.101 · Lab 3** (Unseen BJT Biasing + 3-Transistor Push-Pull Audio Amp + RLC) | 12 | 2 (`1–6`, `7–12`) | 17.08 | **8** | All parts (`1a`, `1b` variants, Exp 3, Exp 4, Fig 5) | **1** *(3-Transistor Push-Pull Amp: DC 1.11 V, 1.06 Vpp, 20.5 dB)* | **7** *(shared `R1, R2` fillable in 1 click)* | **0** | **0** |
| **MIT 6.101 · Lab 5** (18p: Class AB, ECG, Sallen-Key) | 18 | 4 | — | — | — | — | — | — | **Blocked by Gemini free-tier quota (`HTTP 429` on `gemini-3-flash-preview`, `140 s` timeout on `flash-lite`; recorded honestly)** |
