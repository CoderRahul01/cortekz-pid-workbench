import asyncio
import json
from pathlib import Path

import anthropic
import httpx
import pytest

from backend import extraction_pipeline as ep
from backend.models import SheetPlan, TileExtraction, Verdicts
from backend.pdf_processor import Sheet, Span, build_anchors, build_tiles
from backend.qa_checks import run_checks


def make_sheet(*labels):
    """labels: (text, x, y) on a 1000x1000 page"""
    spans = [Span(t, (x, y, x + 0.007 * len(t), y + 0.01), "native") for t, x, y in labels]
    anchors = build_anchors(spans, 1000, 1000)
    return Sheet(1000, 1000, "native", tuple(spans), tuple(anchors), tuple(build_tiles(anchors, 1000, 1000)))


def anchor(sheet, text):
    return next(a for a in sheet.anchors if a.text == text)


def item(category, tag, ids=(), symbol=None, **data):
    return {"category": category, "tag": tag, "anchor_ids": list(ids), "symbol": symbol, "data": data}


def test_same_tag_from_two_tiles_becomes_one_row_with_merged_data():
    s = make_sheet(("LT", 0.5, 0.5), ("30121", 0.49, 0.515))
    a = anchor(s, "LT-30121").id
    row, = ep.reconcile([item("instrument", "LT-30121", [a], notes=""), item("instrument", "LT 30121", [a], notes="on K1")], s)
    assert len(row["locations"]) == 1 and row["data"]["notes"] == "on K1" and row["confidence"] == "high"


def test_box_covers_the_bubble_text_and_ignores_model_coordinates():
    s = make_sheet(("LT", 0.5, 0.5), ("30121", 0.49, 0.515))
    a = anchor(s, "LT-30121")
    row, = ep.reconcile([item("instrument", "LT-30121", [], symbol=(0.0, 0.0, 0.1, 0.1))], s)
    b = row["locations"][0]
    assert b[0] <= a.bbox[0] and b[1] < a.bbox[1] and b[2] >= a.bbox[2] and b[3] > a.bbox[3]
    assert not row["approximate"]


def test_repeated_line_label_is_one_row_with_every_location():
    s = make_sheet(('3"-PT-20-102-BC', 0.1, 0.1), ('3"-PT-20-102-BC', 0.7, 0.7))
    row, = ep.reconcile([item("line", '3"-PT-20-102-BC')], s)
    assert len(row["locations"]) == 2


def test_disagreement_between_claude_and_text_is_low_confidence():
    s = make_sheet(('4"-DC-2D-30119-BC01', 0.1, 0.1))
    row, = ep.reconcile([item("line", '4"-DC-20-30119-BC01', [s.anchors[0].id])], s)
    assert row["confidence"] == "low" and "2D" in row["confidence_reason"]


def test_untagged_valves_merge_by_symbol_not_by_shared_label():
    s = make_sheet(('3/4"', 0.5, 0.5))
    a = s.anchors[0].id
    rows = ep.reconcile([item("valve", "", [a], (0.45, 0.5, 0.47, 0.52)), item("valve", "", [a], (0.451, 0.5, 0.471, 0.52)),
                         item("valve", "", [a], (0.55, 0.5, 0.57, 0.52)), item("valve", "", [], (0.8, 0.8, 0.82, 0.82))], s)
    assert [r["tag"] for r in rows] == ["NO-TAG-01", "NO-TAG-02", "NO-TAG-03"]
    assert rows[2]["approximate"] and rows[2]["confidence"] == "low"


def test_unknown_anchor_ids_are_ignored():
    s = make_sheet(("X", 0.1, 0.1))
    row, = ep.reconcile([item("equipment", "V-1", ["A999"])], s)
    assert row["locations"] == [] and row["confidence"] == "low"


PLAN = dict(title="T", drawing_number="D", revision="", summary="", tag_conventions="", legend_notes="", equipment=[], nozzles=[])


class FakeGateway:
    def __init__(self, error=None, missed="PT-200"):
        self.error, self.missed, self.judged = error, missed, []

    async def extract(self, schema, **request):
        if self.error:
            raise self.error
        if schema is SheetPlan:
            return SheetPlan(**PLAN)
        text = request["messages"][0]["content"][-1]["text"]
        if schema is Verdicts:
            self.judged.append(text)
            a = text.split("\n")[1].split(":")[0]
            return Verdicts(verdicts=[dict(anchor_id=a, category="instrument", tag=self.missed, description="", reason="")])
        found = []
        if '"LT-100"' in text:
            found = [dict(anchor_ids=[], symbol_box=[], tag="LT-100", loop_id="100", measured_variable="Level", function="Transmitter",
                          mounting_location="Field", connected_to="", fail_action="", notes="", visual_evidence="")]
        return TileExtraction(instruments=found, lines=[], valves=[], equipment=[])


@pytest.fixture
def prepared(monkeypatch, tmp_path):
    from PIL import Image

    sheet = make_sheet(("LT", 0.2, 0.2), ("100", 0.198, 0.215), ("PT", 0.6, 0.6), ("200", 0.598, 0.615))

    def fake(pdf, page, out):
        for name in ["view", "overview", *(f"tile{i}" for i in range(6))]:
            Image.new("RGB", (400, 400), "white").save(tmp_path / f"{name}.png")
        return sheet

    monkeypatch.setattr(ep, "prepare", fake)

    # A thread pool, because the patched function cannot cross a process boundary.
    from concurrent.futures import ThreadPoolExecutor

    def run(gateway):
        with ThreadPoolExecutor(1) as pool:
            return asyncio.run(ep.Pipeline(gateway, pool).run("s", Path("x"), 0, tmp_path, lambda *_: None))

    return run


def test_audit_recovers_a_missed_instrument(prepared):
    gateway = FakeGateway()
    result = prepared(gateway)
    rows = {r["tag"]: r for r in result["items"]}
    assert rows["LT-100"]["confidence"] == "high"
    assert rows["PT-200"]["origin"] == "audit" and rows["PT-200"]["confidence"] == "medium"
    assert "LT-100" not in gateway.judged[0]


def test_unreachable_claude_gives_marked_drafts_and_a_warning(prepared):
    result = prepared(FakeGateway(error=anthropic.APIConnectionError(request=httpx.Request("POST", "http://x"))))
    assert {r["tag"] for r in result["items"]} == {"LT-100", "PT-200"}
    assert all(r["origin"] == "text" and r["confidence"] == "low" for r in result["items"])
    assert "could not be reached" in result["warnings"][0]


def row(category, tag, locations=1, **data):
    return {"category": category, "tag": tag, "data": data, "locations": [[0.1 * n, 0, 0.1 * n + 0.01, 0.01] for n in range(locations)],
            "source_text": [], "review_status": "pending"}


def codes(items, labels=()):
    return {(f["code"], *f["tags"]) for f in run_checks(items, [{"id": "A", "text": t, "bbox": [0, 0, 1, 1]} for t in labels])}


def test_qa_checks():
    items = [row("valve", "PSV-1", valve_type="PSV", special_requirements="SET @ TBA barg"),
             row("valve", "PSV-2", valve_type="PSV", special_requirements="SET @ 25 barg"),
             row("valve", "LV-10", valve_type="Control", fail_position="FC"), row("valve", "PV-11", valve_type="Control", fail_position="FC"),
             row("instrument", "PIC-11"), row("instrument", "FT-5", 2), row("instrument", "I-5", 3),
             row("nozzle", "N6A/B", service="DRAIN"), row("nozzle", "N9", service="SPARE")]
    found = codes(items, ["DRAFT - NOT FOR CONSTRUCTION", "N6A/B", "N6A", "N6B", "N9"])
    assert found == {("DRAFT",), ("PSV-SET", "PSV-1"), ("LOOP", "LV-10"), ("DUPLICATE", "FT-5"), ("NOZZLE", "N9")}


def test_blanks_in_unread_rows_are_not_reported_as_drawing_errors():
    v = row("valve", "PSV-1", valve_type="PSV") | {"origin": "text"}
    s = row("valve", "SDV-2", valve_type="SDV", fail_position="Unknown")
    assert codes([v, s | {"origin": "text"}]) == set()
    assert codes([s]) == {("FAIL-POS", "SDV-2")}


def test_rejecting_a_row_clears_its_finding():
    v = row("valve", "PSV-1", valve_type="PSV", special_requirements="")
    assert codes([v]) and not codes([v | {"review_status": "rejected"}])
