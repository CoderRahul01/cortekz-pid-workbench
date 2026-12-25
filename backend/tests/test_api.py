import asyncio
import io
import json

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend import main
from backend.ai_gateway import Reply
from backend.chat_agent import ChatAgent


def seed(category, tag, **extra):
    return {"category": category, "tag": tag, "data": {"notes": "=1+1", "loop_id": tag[-1]}, "locations": [[0.4, 0.4, 0.5, 0.5]],
            "confidence": "high", "confidence_reason": "r", **extra}


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(main, "SAMPLE", tmp_path / "none.pdf")
    monkeypatch.setattr(main, "Gateway", lambda: main.__dict__["_gw"](tmp_path))
    from backend.ai_gateway import Gateway

    monkeypatch.setitem(main.__dict__, "_gw", Gateway)
    with TestClient(main.app) as client:
        store = main.app.state.store
        sheet = store.add_sheet("a.pdf", "source.pdf")
        store.update_sheet(sheet, status="ready")
        client.ids = store.add_items(sheet, [seed("instrument", "LT-1"), seed("instrument", "LT-2"), seed("valve", "SDV-1")])
        client.sheet = sheet
        yield client


def test_review_edit_and_export(api):
    lt1, lt2, _ = api.ids
    assert api.patch(f"/api/items/{lt1}", json={"review_status": "approved", "data": {"function": "Transmitter"}}).json()["edited"]
    api.patch(f"/api/items/{lt2}", json={"review_status": "rejected"})
    book = load_workbook(io.BytesIO(api.get(f"/api/sheets/{api.sheet}/export.xlsx").content))
    assert book.sheetnames == ["Overview & Summary", "Instrument List", "Line List", "Valve List", "Equipment & Nozzles", "QA Findings"]
    ws = book["Instrument List"]
    assert [c.value for c in ws["A"]] == ["Tag", "LT-1"]
    assert ws.freeze_panes == "B2" and ws.auto_filter.ref
    notes = ws.cell(2, [c.value for c in ws[1]].index("Notes") + 1)
    assert notes.value == "=1+1" and notes.data_type == "s"
    audit = load_workbook(io.BytesIO(api.get(f"/api/sheets/{api.sheet}/export.xlsx?include_rejected=true").content))
    assert audit["Rejected (audit)"]["A2"].value == "LT-2"


def test_manual_item_and_validation(api):
    url = f"/api/sheets/{api.sheet}/items"
    made = api.post(url, json={"category": "valve", "tag": "HV-9", "x": 0.0, "y": 0.5}).json()
    assert made["origin"] == "manual" and made["locations"][0][0] == 0
    assert api.post(url, json={"category": "valve", "tag": "HV-9", "x": 2, "y": 0.5}).status_code == 422
    assert api.patch("/api/items/nope", json={}).status_code == 404
    assert api.post("/api/sheets/upload", files={"file": ("x.pdf", b"hello")}).status_code == 415


def test_bad_pdf_fails_with_a_clear_message(api):
    sheet = api.post("/api/sheets/upload", files={"file": ("x.pdf", b"%PDF-broken")}).json()["sheet_id"]
    with api.stream("GET", f"/api/sheets/{sheet}/events") as r:
        last = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")][-1]
    assert last["stage"] == "failed" and "Could not open" in last["message"]


class ScriptedGateway:
    def __init__(self, *replies):
        self.replies, self.requests = list(replies), []

    async def call(self, **request):
        self.requests.append(json.loads(json.dumps(request)))
        r = self.replies.pop(0)
        if isinstance(r, str):
            return Reply([{"type": "text", "text": r}], "end_turn", 0, False)
        return Reply([{"type": "tool_use", "id": "t", "name": r[0], "input": r[1]}], "tool_use", 0, False)


def agent(tmp_path, *replies):
    items = [seed(c, t, review_status="pending") for c, t in (("instrument", "LT-1"), ("instrument", "LIC-1"), ("valve", "SDV-2"))]
    gateway = ScriptedGateway(*replies)
    return gateway, ChatAgent(gateway, {"id": "s", "plan": {}, "warnings": []}, items, [], tmp_path)


def test_chat_uses_tools_and_cites_real_tags(tmp_path):
    _, a = agent(tmp_path, ("search_engineering_items", {"category": "instrument"}), "There are <<2>>: [[LT-1]] and [[LIC-1]].")
    out = asyncio.run(a.ask("How many?", []))
    assert out["answer"].startswith("There are 2:") and out["tags"] == ["LT-1", "LIC-1"] and out["verified"]


def test_chat_must_correct_invented_tags_and_counts(tmp_path):
    gateway, a = agent(tmp_path, "There are <<7>>, such as [[XX-9]].", "I found [[LT-1]].")
    out = asyncio.run(a.ask("?", []))
    complaint = gateway.requests[1]["messages"][-1]["content"]
    assert "XX9" in complaint and "7" in complaint and out["verified"]


def test_chat_stops_using_tools_after_four_turns(tmp_path):
    gateway, a = agent(tmp_path, *[("get_qa_findings", {})] * 4, "Nothing found.")
    asyncio.run(a.ask("?", []))
    assert [r["tool_choice"]["type"] for r in gateway.requests] == ["auto"] * 4 + ["none"]


def test_trace_finds_the_loop(tmp_path):
    _, a = agent(tmp_path)
    assert [r["tag"] for r in a._trace({"tag": "LT 1"})["related"]["rows"]] == ["LIC-1"]
