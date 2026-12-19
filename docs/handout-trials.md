# Whole-handout trials

We sent six requests using public university PDFs. One attempt with the previous Flash alias on the Washington amplifier handout timed out after 110.5 seconds. The other five used Gemini 3.1 Flash-Lite with minimal thinking. No private course file was submitted. Results below use the saved responses with the local review pipeline. The prompt changed between trials. This small development sample cannot establish a general accuracy rate or a guaranteed response time.

| Source | Pages | Read time | Steps listed | Circuit proposals | Simulated before input | Need values or probes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Washington EE332, experiment 2](https://people.ece.uw.edu/darling/eefacrbd/EE332LE2rev4.pdf) | 19 | 6.17 s | 7 | 7 | 2 | 5 |
| [Utah, Lab 1](https://my.ece.utah.edu/~angelar/Lab1.pdf) | 9 | 5.06 s | 4 | 4 | 3 | 1 |
| [Kansas EECS 212, Lab 7](https://people.eecs.ku.edu/~s020g129/eecs212_lab/Labs/Lab7.pdf) | 15 | 4.80 s | 3 | 2 | 1 | 1 |
| [Washington EE332, experiment 3](https://people.ece.uw.edu/darling/eefacrbd/EE332LE3rev4.pdf) | 12 | 4.88 s | 6 | 6 | 1 | 5 |
| [MIT 6.101, Lab 3](https://web.mit.edu/6.101/www/s2019/handouts/lab3.pdf) | 12 | 3.99 s | 7 | 5 | 0 | 5 |
| Total | 67 | 4.88 s median among successful reads | 27 | 24 | 7 | 17 |

Read time includes local PDF parsing and the provider round trip. It excludes queueing, browser upload and polling, circuit checks, simulation, teacher edits and saving. Steps include unresolved headings detected by local text extraction. The counts measure proposals, with no estimate for missed diagrams. All seven initially runnable circuits raised review warnings. A successful solve only establishes that the given model and stimulus produced a numerical result.

## Checks against the diagrams

Two selected differential pairs were independently entered from the figures. The comparison used the same simplified QNPN model, a single-ended stimulus and a zero-volt reference on the other base. These two source connections were inferred or completed during import. Confirm the intended input mode before grading any measurements. Both normalized proposals matched the nine reference rows in values and connections using the node mapping in `lab/netcompare.py`.

| Figure | Supply rails | Collector and tail resistances | Selected node | DC reference | Small-signal gain at 1 kHz |
| --- | --- | --- | --- | ---: | ---: |
| Utah p. 5, Fig. 4 | ±10 V | 10 kΩ each | Opposite collector | 5.3411 V | 38.6013 dB |
| Washington experiment 3 p. 10, E3.5 | ±6 V | 5.1 kΩ each | Driven-side collector | 3.3329 V | 34.0126 dB |

Both references and both proposals used ngspice. The comparison tests transcription under these assumptions. It supplies no experimental evidence for transistor parameters, distortion or common-mode behavior.

## Failures and safeguards

- The MIT response linked a three-transistor task to a single-transistor circuit. An explicit count mismatch now breaks the link and flags the task for review. The missing topology still requires reconstruction. Student-selected component values remain open.
- In the Washington amplifier exercise, entering trial resistor values and selecting a collector let all seven proposals run. Some potentiometer and capacitor connections still needed correction. Entering trial values is a workflow test only.
- A circuit without a defined drive, such as a free-running oscillator, needs instructor review. An AC measurement on an ideal op amp cannot establish realistic saturation or startup behavior.
- Some qualitative questions were incorrectly tagged as numerical measurements. The importer keeps ambiguous items for discussion and checks matching quantities locally before generating numeric targets. Review every question and unit before publication.
- Source documents, model responses and keys stay outside the source distribution. Local regression tests use synthetic examples and mocked network calls. Run `python manage.py test lab.test_import_pipeline lab.test_handout lab.test_offline_import` to exercise the importer without a paid request.

See [validation](validation.md) for a separate offline page-by-page benchmark.
