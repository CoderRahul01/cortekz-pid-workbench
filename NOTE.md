# Note

## How it works

The app reads a P&ID twice, in two independent ways, and compares the results.

1. **Text reading** finds every label on the sheet and its exact position. The sample PDF has no text in it at all: each letter is drawn as a shape. So the reader handles PDF text, drawn lettering and scans.
2. **Claude** looks at the whole sheet, then at six overlapping areas up close. It names the items, their type and what they connect to, and points to the label for each tag.

Code then decides the confidence. If Claude's tag matches text on the drawing, the tag is high confidence. If they disagree, the row is low and shows both readings. Claude is never asked how sure it is. A final pass looks again at tag-like labels that no row used.

An engineer checks the uncertain rows first, beside the drawing, and exports to Excel. Separate plain rules flag problems in the drawing itself.

## What had to be learned, and where

- **Tag letters** (ISA-5.1): the first letter is what is measured and the rest is what the device does, so LSHH is a level switch, high-high.
- **Bubble shapes**: a plain circle is in the field, a line through it means the control room, a square around it means the shared control system, and a diamond means safety logic or an interlock. The same interlock can be drawn several times on one sheet and is still one item.
- **Valve notes**: FC, FO and FL are fail positions. LO and LC mean locked open and locked closed.
- **Line numbers** pack size, service, unit, number and pipe class into one tag. The order differs by company, so Claude works it out from each sheet.
- **Sources**: the sample sheet and its notes, general ISA-5.1 references, and Anthropic's documentation. For the method, arXiv 2609.05880, 2510.03376, 2411.13929 and 2502.18928, read as abstracts only.

## What not to trust

- **Connections**: "connected to", "from" and "to" are Claude following lines by eye. Nothing cross-checks them. High confidence covers the tag only.
- **Bubble type and fail position** are also Claude's reading alone.
- **Untagged valves**: small vents and drains are the easiest to miss, and are numbered by the app (NO-TAG-01).
- **Scans**: on a 200 DPI scan of the sample, the text reader found 52 of 54 bubbles and none of the 11 interlock diamonds. Those then depend on Claude alone.
- **Text reader scores**: it once read 4"-DC-20-30119 as 4"-DC-2D-30119 and reported full certainty. That is why its score alone never makes a row high confidence.
- **An empty Issues tab** does not mean the drawing is right. It checks a short list of rules.

**Measured live on the sample HP separator sheet (`P&ID.pdf`):**
- **Time & cost:** 1m 37s end-to-end (replays free from disk cache), **$0.4137** total via `claude-sonnet-5-5` ($0.0502 planner + $0.3635 across 6 tiles). Zero audit calls were needed because all tag-like labels were already claimed.
- **Output:** 151 items — **57 instruments, 54 valves, 22 nozzles, 17 lines, 1 equipment**; **12 QA findings** flagged.
- **Cross-check confidence:** **103 high, 44 medium, 4 low** (remember: high covers the tag text only, not connections).
- **Still not measured:** recall/precision against a ground-truth list written by a process engineer, and accuracy on unseen sheets.
