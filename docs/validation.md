# ScopeSense validation notes

**EE 471 · Özgür Şentürk · Local build 1.1**

The application includes 16 experiments. The 13 newer designs use hand-reviewed teaching models. The evidence below separates three tasks. The first is solving a specified circuit. The second is identifying a handout. The third is measuring a photographed waveform.

## 1. Electrical and file checks

[Per-circuit results](circuits.csv) include DC voltage, both swings and the waveform error. All 13 advanced examples passed the following checks.

- Each ngspice run returned DC operating points, a six-decade small-signal sweep and two transient signals. A small-signal response around an off transistor or unbiased rectifier may be near zero even when the driven waveform is large.
- The generated ASC drawing was parsed back into the original component list. LTspice's own netlist exporter independently confirmed node order, names and values for every component. The comparison accounts for a grounded BJT substrate and the Unicode micro prefix. ASC exports carry connectivity and DC values. Use CIR for transient excitation.
- The controlled CIR export was read back and checked with the ScopeSense parser. The comparison run uses a freshly generated deck, never uploaded simulator commands.
- ngspice and LTspice used the same model parameters. Both outputs were interpolated onto 1,024 times spanning periods 9 through 12. The largest RMS difference divided by ngspice output Vpp was **0.03382%** or less, on the bridge rectifier. There is no fitted shift or gain adjustment. This tests agreement under shared assumptions. A bench measurement can differ because of device spread, parasitics, offset, loading and settling.

### Selected circuits and assumptions

| ID | Reference | ScopeSense adaptation |
| --- | --- | --- |
| ee1 | İYTE EE315, experiment 1, p. 7, step 3 | Triangle drive, silicon half-wave rectifier and current-limiting resistor |
| ee2 | EE315, experiment 2, p. 8 | Four-diode bridge, floating drive, 22 µF reservoir and 1.2 kΩ load |
| ee3 | EE315, experiment 3, p. 1, fig. 2 | Biased NPN stage, with a small supply perturbation for sensitivity testing |
| ee4 | EE315, experiment 4, p. 1, fig. 1 | Loaded common emitter with input resistance and two coupling capacitors |
| ee5 | EE315, experiment 5, p. 1, fig. 1 | Threshold and square-law coefficient from the exercise, swept by a triangular drive |
| ee6 | EE315, experiment 6, p. 1 | One bypassed design near 5 mA and 5 V VCE. The selected collector and emitter resistances are 820 Ω and 200 Ω |
| ee7 | EE315, experiment 7, p. 1, figs. 1–2 | Mirror and differential stage combined. The output is the second collector. Differential excitation is single-ended at the first input |
| ee8 | EE315, experiment 8, p. 5, step 2 | Practical integrator with a 1 MHz gain-bandwidth approximation |
| mit2 | [MIT 6.002 Lab 2, p. 3](https://ocw.mit.edu/courses/6-002-circuits-and-electronics-spring-2007/56c767318f89cccd7448ac5e8af375bf_lab2.pdf) | Resistive MOSFET inverter with 0–3 V gate swing and an approximate level-1 device |
| mit5 | [MIT 6.101 Lab 5, p. 5](https://ocw.mit.edu/courses/6-101-introductory-analog-electronics-laboratory-spring-2007/22d7965682d5f260a7b7a7f076cda653_lab5.pdf) | Long-tailed pair with 470 Ω emitter resistors, 12 kΩ collector loads and an ideal input drive |
| cu | [CU Boulder PHYS 3330 Lab 4, fig. 16](https://physicslabs.colorado.edu/courses/phys-3330/lab-guides/lab4/phys3330-lab4.pdf) | Non-inverting gain of 101 with a finite bandwidth model |
| ku | [Kansas EECS 212 Lab 6, p. 2](https://people.eecs.ku.edu/~s020g129/eecs212_lab/Labs/Filter_Design_Lab/Lab_Instructions/Lab6.pdf) | One active low-pass design, gain 10, R = 220 Ω, C = 0.22 µF |
| ucb | [Berkeley EE105 Lab 7](https://www-inst.cs.berkeley.edu/~ee105/sp10/labs/Lab7.pdf) | Common-emitter response with 51 Ω source resistance and added Miller capacitance. Adapted from the online instructions. The original handout was unavailable for local PDF testing |

The local handouts are attributed to B. Özdemirel, İYTE. The MIT references are course materials by Anant Agarwal and Jeffrey Lang for 6.002 and Ron Roscoe for 6.101. The package contains original netlists, explanations and questions. Each design represents a selected task from a lab, with the model choices documented in the application. There is no institutional endorsement. The school archive, vendor datasheet, course PDFs and photos are excluded from the source package.

The Q200 and Q300 models specify generic forward beta, capacitance and transit time. The op-amp approximation combines a voltage-controlled gain stage, one dominant pole and a voltage buffer. It omits supply clipping, bias current, slew rate and output current limits. CMRR here uses the two specified source configurations, a single-ended output and matched transistor models. For the EE315 mirror pair at 1 kHz the two runs give approximately 40.35 dB differential and −46.03 dB common gain, or 86.38 dB CMRR. A real unmatched pair can differ substantially.

## 2. Handout tests

| Method | Observations | Interpretation |
| --- | --- | --- |
| Reviewed template | 8/8 EE315 and 4/4 public lab PDFs | Exact edition lookup, selected page preview, populated form and successful simulation |
| Similar page | 35/36 correct, one abstention | Source pages rendered at 1,100 px maximum side, rotated by 0°, +1.5° or −2.5°, resampled to 540 × 720 and JPEG compressed at quality 58 |
| Other pages | 0/79 false suggestions | Remaining pages of the same documents plus the Berkeley report |
| Automatic only | 0/12 verified simulations | On the selected pages without lookup, the local 4B vision model returned missing, malformed or unsolvable topologies. The titles and some component values could still be useful |
| Negative control | 1/1 recognized | The known [Berkeley answer report](https://people.eecs.berkeley.edu/~wu/ee105/Lab_Solutions/Lab7_Report_Solutions.pdf) is explicitly identified as a report |

The similarity test used derivatives of known pages. A 256-bit descriptor stores low-frequency layout information. Two editions can have similar layouts and different resistor values. A suggestion displays a warning, requires manual review and does not run automatically. Automatic-only mode bypasses both lookup paths. The results provide no estimate of general schematic understanding or the chance of recognizing an unfamiliar device.

### Automatic reading benchmark

The earlier 0/12 result is a visual test of the original automatic reader. The subsequent [local benchmark](handout_benchmark.csv) used 16 cases with [reference netlists](handout_reference/README.md). Three matched connections and component values and ran in ngspice. These were the example with printed rows and two BJT label layouts. Median Netlist Edit Distance was five edits. Some references are teaching adaptations. The benchmark includes development examples and cannot predict success on an unseen diagram.

The separate [whole-document trials](handout-trials.md) cover five public PDFs, including multi-stage designs, incomplete data and a mismatched procedure. No score from the local page benchmark applies to the cloud model.

## 3. Instrument photographs

[Reference values](photo_reference.csv) and [per-frame results](photos.csv) use SI units. A blank reference means that the label was ambiguous or absent. The 21 school images include both GW Instek and ATTEN instruments. Four Rigol images were used during development. Two more photos from Hameg and Keysight were added after the initial tuning. Their failures informed the final rejection rule, so there is no independent test-set accuracy claim.

| Task | EE315 | Public | Scoring |
| --- | --- | --- | --- |
| Read CH1 volts/div | 20/21 | 4/6 | ±2% |
| Read seconds/div | 19/20 | 5/6 | ±2% |
| Read printed Vpp | 15/17 | 2/6 | ±2% |
| Read printed frequency | 20/21 | 3/5 | ±2% |
| Recover Vpp from the curve with suggested scales | 14/17 | 3/6 | ±10% |
| Recover frequency from the curve with suggested scales | 17/21 | 3/5 | ±5% |
| Recover both values and clear consistency checks | 14/17 | 1/5 | Both labels available and both tolerances satisfied |

The original label reader obtained 6/21 voltage scales, 3/20 time scales, 5/17 printed Vpp values and 7/21 frequencies on the same school images. The original curve extraction recovered 0/17 amplitudes and 1/21 frequencies even with supplied scales. Repeated tests on a small development set can overstate future performance. Each comparison includes rejections and missing predictions as failures when a reference is present. The oscilloscope displays and the photographer's figures are reference readings, without an independently calibrated generator or a matching raw CSV.

The program corrects perspective, selects a grid, isolates a trace by color, suppresses legends, interpolates missing columns and checks for repeated periods. A mismatch greater than 12% in Vpp or 8% in frequency blocks trace saving when the corresponding printed value was supplied. A missing baseline prevents reporting absolute RMS or mean from the trace. The user can confirm the ground marker, correct a scale or select a manual crop. The two-channel tool uses sine/cosine least squares at the common fundamental. The phase is output minus input. Its standardized grid target gave **999.96 Hz, 6.0162 dB and −59.991°** versus 1 kHz, 6.0206 dB and −60°. This target is synthetic. Most real photos lack a reference transfer phase.

### Public cases

- [Two Rigol DS2072 captures](https://electronics.stackexchange.com/questions/172657/function-generator-changes-output-amplitude-when-connected-to-resonant-inductive) yielded 4.357 Vpp and 2.667 Vpp against 4.36 Vpp and 2.72 Vpp at the nominal 1 MHz. The printed readings conflicted with the curves. The program flagged both for review.
- The [DS1054Z photograph](https://commons.wikimedia.org/wiki/File:RIGOL_DS1054Z_Digital_Storage_Oscilloscope.jpg) passed both checks. A [DS1074Z split time and FFT view](https://commons.wikimedia.org/wiki/File:Rigol_DS1074Z_Oscilloscope_-_working.jpg) required a time-only crop.
- The [Hameg HMO3004](https://commons.wikimedia.org/wiki/File:Screen_of_Hameg_Oscilloscope_HMO3004_Series.jpg) contained one transition. A first pass proposed a spurious frequency. The repeatability check now declines it.
- The [Keysight DSOX 4024A](https://commons.wikimedia.org/wiki/File:Screen_with_menus_of_Keysight_InfiniiVision_DSOX_4024A.jpg) contains multiple traces, cursors and a spectrum. The automatic pass missed it. A separate manual crop of the top two divisions at 6.6, 18.5, 79, 36 percent, 10 × 2 divisions, 10 V/div and 200 µs/div recovered 11.76 Vpp at 5.987 kHz against 11.946 Vpp at 5.9999 kHz. The manual result is excluded from the automatic scores.

### Reproduction on the development PC

From the project directory, with the local model service running, execute the following PowerShell commands. The scripts emit metrics only and do not publish results. The image IDs refer to indices in the sorted image list in this specific archive. Keep document and capture files in the local test directory.

```powershell
$py = "$env:LOCALAPPDATA\ScopeSense\venv\Scripts\python.exe"
$archive = "$HOME\Downloads\elektronik lab-20261218T141300Z-1-001.zip"
& $py manage.py test --noinput
& $py -m tools.verify_circuits --lt --netlist
& $py -m tools.verify_handouts $archive tmp/bench
& $py -m tools.photo_bench $archive tmp/bench --cache tmp/bench/cache
```

For a fresh OCR pass omit the cache argument. Add **--automatic** to the handout command for another model run with reference matching disabled. Local model outputs can vary. The cached run stores numbers and status messages in the ignored work directory. The public PDF inputs are named mit002, mit101, colorado, kansas and berkeleyRef with the .pdf extension. The four Rigol pictures are ds1054.jpg, ds1074.jpg, [rigol1.jpg](https://i.sstatic.net/5EBgG.jpg) and [rigol2.jpg](https://i.sstatic.net/Dtvox.jpg). The final two pictures use hold_hameg.jpg and hold_keysight.jpg.

CSV columns with the trace prefix use manually transcribed scales. Columns with the auto prefix use proposed scales, before the label conflict veto. The auto_status field identifies which traces would be eligible for saving. CSV files and the app's validation view are snapshots and do not update when the user runs a simulation.
