# Handout reference netlists

`cases.json` lists the handout pages used to measure automatic reading. Each case names a
PDF page and the netlist an instructor would approve. `tools/benchmark_handouts.py` reads
every page with the automatic extractor and scores the draft against this netlist.

| Field | Meaning |
| --- | --- |
| `id` | Short name used in `docs/handout_benchmark.csv` |
| `difficulty` | 1 (single RC) to 5 (multi-transistor or op-amp) |
| `source` | `{"file": ..., "page": n}`, `{"url": ..., "page": n}` or `{"catalog": key}` |
| `figure` | Caption of the circuit on that page |
| `netlist` | Reference netlist; empty while the case is still to be written |
| `checked_by` | Who compared the netlist with the PDF |

Catalog cases reuse the reviewed adaptations in `lab/catalog.py`, with the page stored there.
Those netlists were written for teaching and can simplify the printed figure, so a few edits
on those pages may be deliberate. Say so in the report when you quote their numbers.

Downloaded PDFs are cached in `tmp/handouts/`, which git ignores. Do not commit handout PDFs.

## Scoring

`lab/netcompare.py` finds the node mapping that needs the fewest fixes. One edit is a missing
part, an extra part, a wrong value (more than 1% off) or a part on the wrong nodes. Names do
not matter. Diodes, sources and transistors must keep their polarity or pin order. Any diode
or transistor model of the right type counts as correct. When Gemini lists other circuits on
the page, the closest one is scored.

| Column | Meaning |
| --- | --- |
| `count_ok` | Same number of parts of each type |
| `values_ok` | Counts match and every matched value is within 1% |
| `connections_ok` | Counts match and every part sits on the right nodes |
| `edits` | Netlist Edit Distance (NED): fixes needed before approval |
| `simulates` | ngspice solves the main draft as returned |

## Coverage

The recorded local run covers 16 cases. The Reed amplifier reference is provisional because the original PDF was unavailable. Its pending_review flag excludes it from the scores. Washington experiment 2 uses the documented rheostat approximation. See the [whole-document trials](../handout-trials.md) for a separate evaluation.

## Running it

```bash
# Gemini Flash only (needs GEMINI_API_KEY in .env)
python -m tools.benchmark_handouts --modes flash

# All three paths, including the EE315 and public PDFs used by verify_handouts
python -m tools.benchmark_handouts --modes local flash pro \
    --archive "~/Downloads/elektronik lab.zip" --folder tmp/bench
```

`local` needs Ollama on port 11439. `pro` uses `gemini-3.1-pro-preview` and is billed per
page. The script writes `docs/handout_benchmark.csv` and prints a Markdown table for
`docs/validation.md`.
