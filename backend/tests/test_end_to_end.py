"""The whole app against a stand-in Claude server, through the real SDK, streaming and HTTP."""
import json
import socket
import threading
import time

import pymupdf
import pytest
import uvicorn
from fastapi.testclient import TestClient

from backend import ai_gateway, main
from backend.isa import classify
from backend.review import keep_review
from backend.tests import fake_claude


@pytest.fixture
def claude(monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(fake_claude.app, port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    fake_claude.app.state.down, fake_claude.app.state.requests = False, []
    yield fake_claude.app.state
    server.should_exit = True
    thread.join(5)


@pytest.fixture
def api(tmp_path, monkeypatch, claude):
    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(main, "SAMPLE", tmp_path / "none.pdf")
    monkeypatch.setattr(main, "Gateway", lambda: ai_gateway.Gateway(tmp_path))
    with TestClient(main.app) as client:
        yield client


def drawing() -> bytes:
    page = (doc := pymupdf.open()).new_page(width=1200, height=800)
    for x, y, text in ((200, 200, "FT-7001"), (500, 200, "FV-7001"), (800, 500, "TT-7002"), (300, 600, '6"-CW-7003-A1B')):
        page.insert_text((x, y), text, fontsize=12)
    return doc.tobytes()


def wait(api, sheet):
    with api.stream("GET", f"/api/sheets/{sheet}/events") as r:
        return [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")][-1]


def rows(api, sheet):
    return {i["tag"]: i for i in api.get(f"/api/sheets/{sheet}").json()["items"]}


def test_read_review_ask_and_read_again(api, claude):
    assert api.get("/api/ai").json()["ready"]
    sheet = api.post("/api/sheets/upload", files={"file": ("new.pdf", drawing())}).json()["sheet_id"]
    assert wait(api, sheet)["stage"] == "done"
    got = api.get(f"/api/sheets/{sheet}").json()
    assert got["report"]["ai"] == "full" and got["report"]["areas"] == [6, 6] and got["cost_usd"] > 0 and got["tokens"] > 0
    first = rows(api, sheet)
    assert {"FT-7001", "FV-7001", "TT-7002", '6"-CW-7003-A1B'} == set(first)
    assert all(i["origin"] == "ai" and i["confidence"] == "high" for i in first.values())

    answer = api.post(f"/api/sheets/{sheet}/chat", json={"question": "Which valves?"}).json()
    assert answer["tags"] == ["FV-7001"] and answer["verified"] and "<<" not in answer["answer"]

    api.post(f"/api/sheets/{sheet}/review", json={"ids": [first["FT-7001"]["id"], first["TT-7002"]["id"]], "review_status": "approved"})
    api.patch(f"/api/items/{first['FV-7001']['id']}", json={"data": {"size": "4\""}, "engineer_note": "checked on site"})

    calls, spent = len(claude.requests), got["cost_usd"]
    claude.down = True  # saved replies must still work with Claude offline
    api.get("/api/ai?fresh=true")
    api.post(f"/api/sheets/{sheet}/extract")
    assert wait(api, sheet)["stage"] == "done"
    again = rows(api, sheet)
    assert len(claude.requests) == calls and api.get(f"/api/sheets/{sheet}").json()["report"]["ai"] == "full"
    assert again["FT-7001"]["review_status"] == "approved" and again["FV-7001"]["data"]["size"] == '4"'
    assert again["FV-7001"]["engineer_note"] == "checked on site"
    assert spent <= api.get("/api/sheets").json()["total_cost_usd"] < spent + 0.01


def test_a_worse_second_reading_never_replaces_the_first(api, claude, tmp_path):
    sheet = api.post("/api/sheets/upload", files={"file": ("new.pdf", drawing())}).json()["sheet_id"]
    wait(api, sheet)
    for f in (tmp_path / "llm_cache").glob("*.json"):
        f.unlink()
    claude.down = True
    status = api.get("/api/ai?fresh=true").json()
    assert not status["ready"] and status["problem"] == "the API key was rejected"
    api.post(f"/api/sheets/{sheet}/extract")
    wait(api, sheet)
    got = api.get(f"/api/sheets/{sheet}").json()
    assert got["report"]["ai"] == "full" and all(i["origin"] == "ai" for i in got["items"])
    assert "earlier rows were kept" in got["warnings"][-1]
    assert api.post(f"/api/sheets/{sheet}/chat", json={"question": "?"}).status_code == 503


@pytest.mark.parametrize("tag, kind", [
    ("20-LT-0101", "instrument"), ("PDIT 4401B", "instrument"), ("TIC-101", "instrument"), ("110-PSV-2001A", "valve"), ("ESDV-9", None),
    ('10"-P-1501-B2A-HC', "line"), ("200-HC-10-1502-A1A", "line"), ("P-101A", None), ("NOTE 3", None), ("ASME VIII", None)])
def test_other_plants_tag_styles(tag, kind):
    assert classify(tag) == kind


def test_a_page_that_does_not_exist_is_explained(api):
    sheet = api.post("/api/sheets/upload", files={"file": ("new.pdf", drawing())}, data={"page": "5"}).json()["sheet_id"]
    last = wait(api, sheet)
    assert last["stage"] == "failed" and "page" in last["message"].lower()


def row(tag, **extra):
    return {"id": tag, "sheet_id": "s", "position": 0, "category": "valve", "tag": tag, "data": {}, "locations": [[0.1, 0.1, 0.2, 0.2]],
            "confidence_reason": "r", "origin": "ai", "review_status": "pending", "engineer_note": "", "edited": 0, **extra}


def test_reviewed_rows_survive_a_new_reading():
    old = [row("V-1", review_status="approved", data={"size": "2"}), row("V-2", review_status="approved"), row("V-3", review_status="rejected"),
           row("V-FIXED", edited=1, locations=[[0.7, 0.7, 0.8, 0.8]]), row("V-GONE", origin="manual", review_status="approved"), row("V-OLD")]
    new = [row("V-1", data={"size": "2"}), row("V-2", data={"size": "3"}), row("V-3"), row("V-WRONG", locations=[[0.7, 0.7, 0.8, 0.8]])]
    out = {r["tag"]: r for r in keep_review(old, new)}
    assert set(out) == {"V-1", "V-2", "V-3", "V-FIXED", "V-GONE"}
    assert (out["V-1"]["review_status"], out["V-3"]["review_status"]) == ("approved", "rejected")
    assert out["V-2"]["review_status"] == "pending" and "new details" in out["V-2"]["confidence_reason"]
