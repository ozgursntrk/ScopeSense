# Offline schematic review

## Reproduce

Download the original [UC Riverside EE100B Lab 1](https://faculty.ucr.edu/~vladimf/ee100b/EE100B-Lab1.pdf), [Michigan EECS 311 Lab 1](https://www.eecs.umich.edu/courses/eecs311/f09/labs/lab1.pdf) and [Washington BEE 233 filters](https://staff.washington.edu/kd1uj/BEE233/Lab4/BEE%20233%20Lab%204%20Opamp%20filters.pdf). Use the project Python environment with ngspice. Pass the files in this order.

```
python -m tools.check_vector_import riverside.pdf michigan.pdf washington.pdf
```

The script calls the offline importer on whole PDFs. The test harness selects the listed pages, fills missing fields and checks graph edits against manually transcribed references. No reference graphs, page numbers or school-specific constants from this test are supplied to the extractor. The public PDFs are not included.

## Coverage and assumptions

| PDF page | Electrical check | Test input |
| --- | --- | --- |
| Riverside 2 | Matched NMOS mirror, DC operating point | Select second drain |
| Riverside 4 | Four NMOS differential stage, single-ended gain | Select driven-side drain, ground second input |
| Michigan 3 | One Sallen-Key stage, equal component values | Choose both R = 10 kΩ and both C = 10 nF |
| Washington 6 | Inverter | Choose 1 kΩ and 10 kΩ |
| Washington 7 | Ideal and shunted integrators | Enter 1 kΩ and 220 nF for the first. Second uses printed values |
| Washington 8 | Differentiator | Enter 1 kΩ and 220 nF |
| Washington 9 | Loaded low-pass | Printed values |

AC checks use 1 kHz and a 10 mV peak test drive. The generic MN device assumes equal geometry, 1.4 V threshold, 0.01 A/V² transconductance parameter and zero channel length modulation. The linear op-amp equations approximate the simulated finite gain macro. These checks do not validate real device parameters, offset, clipping, bandwidth over a sweep, transient accuracy or a student's component design. Positional IDs may differ from the source where labels are missing or outlined. Inspect the source before grading.

All eight selected graphs had zero edits after filling inputs. DC error was below 1 µV. Maximum AC gain and phase differences were 0.00096 dB and 0.0026 degrees. This is a regression set. It cannot estimate success on future documents.

## First encounters

The first four development PDFs had no verified automatic drafts at baseline. Vector tracing subsequently recovered the three listed Riverside and Michigan stages. [Missouri S&T experiment 7](https://ece.mst.edu/media/academic/ece/documents/coursenotes/ee3101electronicsilab/EE_3101_Experiment_7.pdf) remained unresolved. [Riverside Lab 2](https://faculty.ucr.edu/~vladimf/ee100b/EE100B-Lab2.pdf) asks for a design and was not scored as a completed schematic.

A separate first pass at 43f6637 found three valid partial graphs in Washington, pages 6, 8 and 9. The two on page 7 were recovered after development on that document. [UC Davis COSMOS](https://chiang.physics.ucdavis.edu/COSMOS/OpAmp_Lab.pdf) and [UC Davis E100 lab 5](https://www.ece.ucdavis.edu/~hurst/E100/labs/lab5.pdf) yielded no drafts. [Missouri S&T experiment 8](https://ece.mst.edu/media/academic/ece/documents/coursenotes/ee3101electronicsilab/EE_3101_Experiment_8.pdf) yielded an unusable local vision draft with open op-amp inputs flagged for review. Offline and local vision were tested. No cloud model was invoked.

Next, evaluate scanned figures, rotated symbols, mixed polarities and multiple stages connected across a page on a new blind set. Keep image-only predictions in review until terminals can be independently checked. A successful numerical solve alone cannot establish pin correctness.
