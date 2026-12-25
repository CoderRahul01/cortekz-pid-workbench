"""Styled Excel workbook of the reviewed lists."""
import io
from collections import Counter
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

REVIEW = [("Review status", "review_status"), ("Confidence", "confidence"), ("Engineer note", "engineer_note")]
LISTS = {
    "Instrument List": (("instrument",), [("Loop", "loop_id"), ("Variable", "measured_variable"), ("Function", "function"),
        ("Location", "mounting_location"), ("Connected to", "connected_to"), ("Fail action", "fail_action"), ("Notes", "notes")]),
    "Line List": (("line",), [("Size", "size"), ("Service", "fluid_service"), ("Unit", "unit"), ("Pipe spec", "pipe_spec"),
        ("From", "from_location"), ("To", "to_location"), ("Notes", "notes")]),
    "Valve List": (("valve",), [("Type", "valve_type"), ("Size", "size"), ("Fail position", "fail_position"),
        ("Special requirements", "special_requirements"), ("Line", "associated_line"), ("Actuator / accessories", "actuator_accessories"), ("Notes", "notes")]),
    "Equipment & Nozzles": (("equipment", "nozzle"), [("Kind", "_category"), ("Name", "name"), ("Type", "equipment_type"), ("Size", "size"),
        ("Service", "service"), ("On equipment", "equipment_tag"), ("Design pressure", "design_pressure"), ("Design temp", "design_temp"),
        ("Operating", "operating_conditions"), ("Material", "material"), ("Notes", "notes")]),
}
HEAD, HEAD_FONT = PatternFill("solid", fgColor="1E293B"), Font(bold=True, color="FFFFFF")
STATUS = {"approved": PatternFill("solid", fgColor="D1FAE5"), "rejected": PatternFill("solid", fgColor="FFE4E6")}


def build_workbook(sheet: dict[str, Any], items: list[dict[str, Any]], findings: list[dict[str, Any]], *, include_rejected: bool = False) -> bytes:
    book = Workbook()
    live = [i for i in items if i["review_status"] != "rejected"]
    plan, status = sheet["plan"], Counter(i["review_status"] for i in items)
    overview = book.active
    overview.title = "Overview & Summary"
    rows = [("Sheet", sheet["name"]), ("Title", plan.get("title", "")), ("Drawing number", plan.get("drawing_number", "")),
            ("Revision", plan.get("revision", "")), ("Summary", plan.get("summary", "")), ("", ""),
            *[(name, sum(i["category"] in cats for i in live)) for name, (cats, _) in LISTS.items()], ("QA findings", len(findings)), ("", ""),
            ("Approved", status["approved"]), ("Not yet reviewed", status["pending"]), ("Rejected (not in the lists)", status["rejected"]),
            *[("Warning", w) for w in sheet["warnings"]]]
    for r, row in enumerate(rows, 1):
        for c, value in enumerate(row, 1):
            _put(overview, r, c, value).alignment = Alignment(wrap_text=True, vertical="top")
        overview.cell(r, 1).font = Font(bold=True)
    overview.column_dimensions["A"].width, overview.column_dimensions["B"].width = 30, 90

    for name, (categories, columns) in LISTS.items():
        _table(book.create_sheet(name), [i for i in live if i["category"] in categories], columns)
    qa = book.create_sheet("QA Findings")
    _grid(qa, ["Severity", "Finding", "Detail", "Tags"], [[f["severity"], f["title"], f["detail"], ", ".join(f["tags"])] for f in findings])
    if include_rejected:
        _table(book.create_sheet("Rejected (audit)"), [i for i in items if i["review_status"] == "rejected"], [("Kind", "_category"), ("Notes", "notes")])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _table(ws, items: list[dict[str, Any]], columns: list[tuple[str, str]]) -> None:
    body = [[i["tag"], *[i["category"].title() if k == "_category" else i["data"].get(k, "") for _, k in columns], *[i[k] for _, k in REVIEW]] for i in items]
    _grid(ws, ["Tag", *[h for h, _ in columns], *[h for h, _ in REVIEW]], body)
    for r, i in enumerate(items, 2):
        if fill := STATUS.get(i["review_status"]):
            ws.cell(r, len(columns) + 2).fill = fill


def _grid(ws, header: list[str], body: list[list[Any]]) -> None:
    for r, row in enumerate([header, *body], 1):
        for c, value in enumerate(row, 1):
            cell = _put(ws, r, c, value)
            if r == 1:
                cell.fill, cell.font = HEAD, HEAD_FONT
            else:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "B2"
    ws.auto_filter.ref = ws.dimensions
    for c in range(1, len(header) + 1):
        longest = max(len(str(row[c - 1])) for row in [header, *body])
        ws.column_dimensions[get_column_letter(c)].width = min(48, max(10, longest + 3))


def _put(ws, r: int, c: int, value: Any):
    cell = ws.cell(r, c, value)
    if isinstance(value, str):
        cell.data_type = "s"  # text from a drawing must never run as a formula
    return cell
