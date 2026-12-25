"""Deterministic drawing checks. Run on every read, so fixing or rejecting a row updates them."""
import re
from collections import defaultdict
from typing import Any

from backend.isa import TAG, normalize

UNRESOLVED = re.compile(r"\b(TBA|TBC|TBD|HOLD)\b", re.I)
DRAFT = re.compile(r"NOT FOR CONSTRUCTION|\bDRAFT\b|\bPRELIMINARY\b", re.I)


def run_checks(items: list[dict[str, Any]], anchors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    live = [i for i in items if i["review_status"] != "rejected"]
    by = defaultdict(list)
    for i in live:
        by[i["category"]].append(i)
    findings: list[dict[str, Any]] = []

    def add(code: str, severity: str, title: str, detail: str, rows=(), boxes=None) -> None:
        findings.append({
            "id": f"{code}-{sum(f['code'] == code for f in findings) + 1}", "code": code, "severity": severity,
            "title": title, "detail": detail, "tags": [r["tag"] for r in rows],
            "locations": boxes if boxes is not None else [b for r in rows for b in r["locations"]]})

    if banners := [a for a in anchors if DRAFT.search(a["text"])]:
        add("DRAFT", "high", "Drawing is not issued for construction", banners[0]["text"], boxes=[a["bbox"] for a in banners])

    for v in by["valve"]:
        d = v["data"]
        # Rows Claude did not read in full have blanks that say nothing about the drawing.
        read = v.get("origin", "ai") not in ("text", "audit") or v.get("edited")
        kind = f"{d.get('valve_type', '')} {v['tag']}".upper()
        if re.search(r"\bP?[SR]V\b|PSV|PRV|RELIEF|SAFETY", kind):
            setting = d.get("special_requirements", "")
            if read and not re.search(r"\d", re.sub(r"\b[A-Z]+-\d+\w*", "", setting)):
                add("PSV-SET", "high", f"{v['tag']}: no set pressure", f"Read from the drawing: {setting}" if setting else "No setting was read near this valve. Check the drawing.", [v])
        elif re.search(r"SDV|XV|BDV|CONTROL|SHUTDOWN|BLOWDOWN", kind) and read and d.get("fail_position") in ("", None, "Unknown"):
            add("FAIL-POS", "medium", f"{v['tag']}: no fail position", "FC, FO or FL was not read next to this valve. Check the drawing.", [v])
        if d.get("valve_type", "").lower().startswith("control") and (m := TAG.fullmatch(v["tag"].upper())):
            loop = [i for i in by["instrument"] if (t := TAG.fullmatch(i["tag"].upper())) and t[2] == m[2] and t[1][0] == m[1][0]]
            if not any("C" in TAG.fullmatch(i["tag"].upper())[1][1:] for i in loop):
                add("LOOP", "medium", f"{v['tag']}: no controller in its loop", f"No controller numbered {m[2]} was found on this sheet.", [v])

    for category, label in (("line", "Line"), ("equipment", "Equipment"), ("nozzle", "Nozzle")):
        for i in by[category]:
            open_fields = [k.replace("_", " ") for k, v in i["data"].items() if isinstance(v, str) and UNRESOLVED.search(v)]
            if open_fields or UNRESOLVED.search(i["tag"]):
                add("TBA", "medium", f"{label} {i['tag']}: unresolved data", f"Still open: {', '.join(open_fields) or 'tag'}", [i])
    claimed = {t for i in live for t in i["source_text"]}
    if loose := [a for a in anchors if UNRESOLVED.search(a["text"]) and a["text"] not in claimed or a["text"].strip().upper() == "TBA"]:
        add("TBA-NOTE", "low", f"{len(loose)} other TBA, TBC or HOLD labels", "Sizes or notes not yet decided on the drawing.",
            boxes=[a["bbox"] for a in loose])

    drawn = {normalize(a["text"]) for a in anchors}
    for n in by["nozzle"]:
        # The schedule row itself is a label, so a nozzle counts as drawn only if its mark appears a second time.
        marks = _marks(n["tag"])
        seen = sum(normalize(a["text"]) == normalize(n["tag"]) for a in anchors)
        if seen < 2 and not any(m in drawn for m in marks if m != normalize(n["tag"])):
            add("NOZZLE", "medium", f"Nozzle {n['tag']}: in the schedule, not found on the drawing", n["data"].get("service", ""), [n])

    for i in by["instrument"]:
        if len(i["locations"]) > 1 and not i["tag"].upper().startswith("I-"):
            add("DUPLICATE", "medium", f"{i['tag']} appears {len(i['locations'])} times", "One tag should identify one instrument.", [i])
    numbers = defaultdict(list)
    for ln in by["line"]:
        parts = ln["tag"].split("-")
        if len(parts) >= 4:
            numbers["-".join(parts[1:-1])].append(ln)
    for rows in numbers.values():
        if len({normalize(r["tag"]) for r in rows}) > 1:
            add("LINE-CLASH", "medium", f"One line number, {len(rows)} descriptions", ", ".join(r["tag"] for r in rows), rows)
    order = {"high": 0, "medium": 1, "low": 2}
    return sorted(findings, key=lambda f: order[f["severity"]])


def _marks(tag: str) -> set[str]:
    """N6A/B covers N6A and N6B; N8A-E covers N8A to N8E."""
    tag = tag.upper().replace(" ", "")
    if m := re.fullmatch(r"([A-Z]+\d+)([A-Z])-([A-Z])", tag):
        return {normalize(tag)} | {m[1] + chr(c) for c in range(ord(m[2]), ord(m[3]) + 1)}
    if m := re.fullmatch(r"([A-Z]+\d+)([A-Z](?:/[A-Z])+)", tag):
        return {normalize(tag)} | {m[1] + c for c in m[2].split("/")}
    return {normalize(tag)}
