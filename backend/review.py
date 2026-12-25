"""Carries an engineer's work across when a sheet is read again. Nothing a person did is ever dropped."""
from typing import Any

from backend.isa import normalize

BLANK = ("", "Unknown", None)


def touched(row: dict[str, Any]) -> bool:
    return bool(row["review_status"] != "pending" or row["edited"] or row["engineer_note"] or row["origin"] == "manual")


def _same_item(old: dict[str, Any], new: dict[str, Any]) -> bool:
    if old["category"] != new["category"]:
        return False
    untagged = old["tag"].startswith("NO-TAG") or new["tag"].startswith("NO-TAG")
    if not untagged and normalize(old["tag"]) == normalize(new["tag"]):
        return True
    if not old["locations"] or not new["locations"] or not (untagged or old["edited"]):
        return False
    a, b = old["locations"][0], new["locations"][0]  # a corrected or missing tag: compare by place instead
    return abs(a[0] + a[2] - b[0] - b[2]) < 0.012 and abs(a[1] + a[3] - b[1] - b[3]) < 0.012


def keep_review(old: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows, taken = list(new), set()
    for o in filter(touched, old):
        n = next((k for k, r in enumerate(new) if k not in taken and _same_item(o, r)), None)
        if n is None:
            rows.append({k: v for k, v in o.items() if k not in ("id", "sheet_id", "position")})
            continue
        taken.add(n)
        row = dict(new[n])
        row |= {"engineer_note": o["engineer_note"], "edited": o["edited"], "review_status": o["review_status"]}
        if o["edited"] or o["origin"] == "manual":  # what a person typed wins over a new reading
            row["tag"] = o["tag"]
            row["data"] = {**row["data"], **{k: v for k, v in o["data"].items() if v not in BLANK}}
        changed = any(v not in BLANK and v != o["data"].get(k) for k, v in row["data"].items() if k != "visual_evidence")
        if o["review_status"] == "approved" and changed:
            row["review_status"] = "pending"
            row["confidence_reason"] += ". You approved this before these new details were read"
        rows[n] = row
    order = {"instrument": 0, "line": 1, "valve": 2, "equipment": 3, "nozzle": 4}
    return sorted(rows, key=lambda r: order[r["category"]])
