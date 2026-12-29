"""A stand-in for the Claude API that speaks its real wire format, for tests and offline UI work.

Its answers are made up from the label list in each request. They say nothing about real accuracy.
Run it with: python -m uvicorn backend.tests.fake_claude:app --port 8799
"""
import json
import re

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from backend.isa import classify, describe, valve_type

app = FastAPI()
app.state.down = False
app.state.requests = []
LABEL = re.compile(r'\[(\S+) "(.*?)" @ ')


@app.get("/v1/models")
def models():
    if app.state.down:
        return JSONResponse({"type": "error", "error": {"type": "authentication_error", "message": "bad key"}}, 401)
    return {"data": [
        {"id": m, "type": "model", "display_name": m, "created_at": "2026-01-01T00:00:00Z"}
        for m in ("claude-sonnet-5-5", "claude-haiku-5-5")
    ]}


@app.get("/v1/models/{model}")
def model(model: str):
    if app.state.down:
        return JSONResponse({"type": "error", "error": {"type": "authentication_error", "message": "bad key"}}, 401)
    return {"id": model, "type": "model", "display_name": model, "created_at": "2026-01-01T00:00:00Z"}


@app.post("/v1/messages")
async def messages(request: Request):
    body = await request.json()
    app.state.requests.append(body)
    content, stop = _chat(body) if body.get("tools") else ([{"type": "text", "text": json.dumps(_extract(body))}], "end_turn")
    return StreamingResponse(_events(body["model"], content, stop), media_type="text/event-stream")


def _extract(body):
    text = body["messages"][0]["content"][-1]["text"]
    fields = body["output_config"]["format"]["schema"]["properties"]
    if "verdicts" in fields:
        return {"verdicts": [{"anchor_id": i, "category": classify(t) or "not_an_item", "tag": t, "description": "", "reason": ""}
                             for i, t in re.findall(r'^(\S+): "(.*)"$', text, re.M)]}
    if "nozzles" in fields:
        return {"title": "Stand-in reading", "drawing_number": "TEST", "revision": "", "summary": "Made-up summary from the stand-in Claude server.",
                "tag_conventions": "", "legend_notes": "", "nozzles": [], "equipment": []}
    out = {"instruments": [], "lines": [], "valves": [], "equipment": []}
    for id_, t in LABEL.findall(text):
        kind = classify(t)
        base = {"anchor_ids": [id_], "symbol_box": [], "tag": t, "notes": ""}
        if kind == "instrument":
            out["instruments"].append({**base, "loop_id": "", "measured_variable": "", "function": "", **describe(t), "mounting_location": "Field",
                                       "connected_to": "", "fail_action": "", "visual_evidence": "Stand-in"})
        elif kind == "valve":
            out["valves"].append({**base, "valve_type": valve_type(t), "size": "", "fail_position": "Unknown", "special_requirements": "",
                                  "associated_line": "", "actuator_accessories": ""})
        elif kind == "line":
            out["lines"].append({**base, "size": t.split("-")[0], "fluid_service": "", "unit": "", "pipe_spec": "", "from_location": "", "to_location": ""})
    return out


def _chat(body):
    last = body["messages"][-1]["content"]
    if isinstance(last, str):
        return [{"type": "tool_use", "id": "toolu_1", "name": "search_engineering_items", "input": {"category": "valve"}}], "tool_use"
    found = json.loads(last[0]["content"])
    return [{"type": "text", "text": f"There are <<{found['total']}>> valves: " + ", ".join(f"[[{r['tag']}]]" for r in found["rows"]) + "."}], "end_turn"


def _events(model_name, content, stop):
    def event(kind, **data):
        return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n"

    usage = {"input_tokens": 1000, "output_tokens": 1}
    yield event("message_start", message={"id": "msg_1", "type": "message", "role": "assistant", "model": model_name, "content": [],
                                          "stop_reason": None, "stop_sequence": None, "usage": usage})
    for n, block in enumerate(content):
        if block["type"] == "text":
            yield event("content_block_start", index=n, content_block={"type": "text", "text": ""})
            yield event("content_block_delta", index=n, delta={"type": "text_delta", "text": block["text"]})
        else:
            yield event("content_block_start", index=n, content_block={**block, "input": {}})
            yield event("content_block_delta", index=n, delta={"type": "input_json_delta", "partial_json": json.dumps(block["input"])})
        yield event("content_block_stop", index=n)
    yield event("message_delta", delta={"stop_reason": stop, "stop_sequence": None}, usage={"output_tokens": 200})
    yield event("message_stop")
