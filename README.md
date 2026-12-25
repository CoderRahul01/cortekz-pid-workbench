# P&ID Workbench

Turns a P&ID sheet (vector PDF, scanned PDF or image) into instrument, line, valve, equipment and nozzle lists that an engineer can check against the drawing, correct, and export to Excel.

## Run it

Needs Python 3.11+ and Node.js 20.19+ or 22.12+.

```bash
cp .env.example .env    # add your key; the file explains both options
./run.sh                # installs, builds and serves http://localhost:8000
```

The first start takes a minute or two. `./run.sh check` tests the key without spending tokens. Without a key the app still runs, but rows come only from text on the drawing and are marked low confidence.

## Use it

1. **Read.** Upload a sheet, or use the sample that loads on first start. The screen shows what each step did and how sure each row is.
2. **Review.** The least certain rows come first. Click a row and the drawing moves to it; click a box on the drawing and its row opens. `A` approves, `R` rejects, `U` undoes, arrow keys move, `/` searches. Double-click a cell to edit it. Approved items turn yellow on the drawing.
3. **Export.** One Excel file with a tab per list, an overview and the drawing issues.

*Issues* lists problems in the drawing itself, such as a relief valve with no set pressure. *Ask* answers questions from the lists and links every tag it mentions.

## How it works

| Step | What happens | Where |
|---|---|---|
| Read the text | Uses the PDF's text if there is any, otherwise reads drawn lettering, otherwise OCR. Every label keeps its position. | `pdf_processor.py` |
| Understand the sheet | Sonnet 5.5 sees the whole sheet and works out tag rules, equipment and nozzles | `extraction_pipeline.py` |
| Look at each area | Sonnet 5.5 reads six overlapping tiles, each with the labels found in it | `extraction_pipeline.py` |
| Check for misses | Haiku 5.5 looks again at tag-like labels nobody claimed | `extraction_pipeline.py` |
| Cross-check | Code compares each tag with the drawing's text and sets confidence and position | `ground()`, `reconcile()` |
| Drawing issues | Plain rules, rerun after every edit | `qa_checks.py` |
| Ask | Haiku 5.5 with five lookup tools; code checks the tags and counts it cites | `chat_agent.py` |

Claude never sets its own confidence. Boxes come from text found on the drawing; if Claude had to estimate a position, the row says so.

**Cost control.** Every Claude reply is saved under `data/`, so repeating a run is free and works offline. New calls stop at `LLM_BUDGET_USD` (default 18).

**Reading a sheet again** keeps edits, notes and decisions. An approved row returns to the queue if the new reading adds or changes details. A reading that gets less far than the last one never replaces it.

## Test it

```bash
.venv/bin/python -m pytest backend/tests
```

The tests use no key and cost nothing. The end-to-end tests run the app against a stand-in Claude server (`backend/tests/fake_claude.py`) that uses the real API format. They prove the connections work. They say nothing about how accurately Claude reads a drawing.

## Limits

- One sheet at a time. Off-page connectors are not followed to other sheets.
- Built for one user on one machine: no login, and the server listens on localhost only.
- See [NOTE.md](NOTE.md) for which output not to trust.
