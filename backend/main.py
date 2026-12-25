"""FastAPI entry point: JSON API under /api, built React app everywhere else."""
import asyncio
import json
import logging
import re
import shutil
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import asynccontextmanager
from multiprocessing import get_context
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

import anthropic
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend.ai_gateway import DATA_DIR, BudgetExceeded, Gateway
from backend.chat_agent import ChatAgent
from backend.config import ConfigError
from backend.db import Store
from backend.excel_exporter import build_workbook
from backend.extraction_pipeline import Pipeline, crop, explain
from backend.qa_checks import run_checks
from backend.review import keep_review

STATIC_DIR = Path(__file__).parent / "static"
SAMPLE = Path(__file__).resolve().parent.parent / "P&ID.pdf"
MAX_UPLOAD = 50 * 1024 * 1024
KINDS = {b"%PDF": ".pdf", b"\x89PNG": ".png", b"\xff\xd8\xff": ".jpg"}
READING = {"none": 0, "partial": 1, "full": 2}
log = logging.getLogger("uvicorn.error")


class Jobs:
    """Runs extractions in the background and keeps each one's progress for the event stream."""

    def __init__(self, store: Store, pipeline: Pipeline):
        self.store, self.pipeline = store, pipeline
        self.events: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
        self.tasks: dict[str, asyncio.Task] = {}

    def start(self, sheet_id: str) -> None:
        self.events[sheet_id] = []
        self.store.update_sheet(sheet_id, status="processing", error=None)
        self.tasks[sheet_id] = asyncio.create_task(self._run(sheet_id))

    async def _run(self, sheet_id: str) -> None:
        def progress(stage: str, message: str, fraction: float) -> None:
            if stage != "done":  # "done" is sent only once the rows are saved
                self.events[sheet_id].append({"stage": stage, "message": message, "progress": fraction})

        sheet = self.store.sheet(sheet_id)
        folder = sheet_dir(sheet_id)
        try:
            result = await self.pipeline.run(sheet_id, folder / sheet["file"], sheet["page"], folder, progress)
            rows, old = result.pop("items"), self.store.items(sheet_id)
            if old and READING[result["report"]["ai"]] < READING[sheet["report"].get("ai", "none")]:
                # This attempt got less far than the last one, so it must not replace it.
                result = {"warnings": [*result["warnings"], "Your earlier rows were kept."]}
            else:
                self.store.add_items(sheet_id, keep_review(old, rows), replace=True)
            self.store.update_sheet(sheet_id, status="ready", **result)
            self.events[sheet_id].append({"stage": "done", "message": "Ready to review", "progress": 1.0})
        except Exception as e:
            known = isinstance(e, ValueError)
            if not known:
                log.exception("Extraction failed for sheet %s", sheet_id)
            message = str(e) if known else "Something went wrong while reading this sheet. The server log has details."
            if self.store.items(sheet_id):  # a failed second attempt leaves the first one usable
                self.store.update_sheet(sheet_id, status="ready", warnings=[f"Reading again failed: {message} Your earlier rows were kept."])
            else:
                self.store.update_sheet(sheet_id, status="failed", error=message)
            self.events[sheet_id].append({"stage": "failed", "message": message, "progress": 1.0})


def sheet_dir(sheet_id: str) -> Path:
    return DATA_DIR / "sheets" / sheet_id


@asynccontextmanager
async def lifespan(app: FastAPI):
    store, gateway = Store(DATA_DIR / "app.db"), Gateway()
    with ProcessPoolExecutor(1, mp_context=get_context("spawn")) as pool:
        app.state.store, app.state.gateway = store, gateway
        app.state.jobs = jobs = Jobs(store, Pipeline(gateway, pool))
        for s in store.sheets():
            if s["status"] == "processing":  # the server stopped mid-run
                store.update_sheet(s["id"], **({"status": "ready"} if s["items"] else {"status": "failed", "error": "Reading was interrupted."}))
        if not store.sheets() and SAMPLE.exists():
            add_sheet(store, jobs, SAMPLE.name, SAMPLE.read_bytes(), ".pdf", 0)
        yield
        for task in jobs.tasks.values():
            task.cancel()


app = FastAPI(title="P&ID Workbench", lifespan=lifespan)


def add_sheet(store: Store, jobs: Jobs, name: str, content: bytes, suffix: str, page: int) -> str:
    sheet_id = store.add_sheet(name, f"source{suffix}", page)
    folder = sheet_dir(sheet_id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"source{suffix}").write_bytes(content)
    jobs.start(sheet_id)
    return sheet_id


def need_sheet(request: Request, sheet_id: str) -> dict[str, Any]:
    if sheet := request.app.state.store.sheet(sheet_id):
        return sheet
    raise HTTPException(404, "Sheet not found")


def need_item(request: Request, item_id: str) -> dict[str, Any]:
    if item := request.app.state.store.item(item_id):
        return item
    raise HTTPException(404, "Item not found")


class ItemPatch(BaseModel):
    tag: str | None = Field(None, min_length=1, max_length=120)
    data: dict[str, str] | None = None
    review_status: Literal["pending", "approved", "rejected"] | None = None
    engineer_note: str | None = Field(None, max_length=2000)


class BulkReview(BaseModel):
    ids: list[str] = Field(max_length=5000)
    review_status: Literal["pending", "approved", "rejected"]


class NewItem(BaseModel):
    category: Literal["instrument", "line", "valve", "equipment", "nozzle"]
    tag: str = Field(min_length=1, max_length=120)
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    data: dict[str, str] = {}


class ChatTurn(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8000)


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    history: list[ChatTurn] = []


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/ai")
async def ai_status(request: Request, fresh: bool = False) -> dict[str, Any]:
    """Whether Claude can be used right now, in words an engineer can act on. Free to call."""
    gateway = request.app.state.gateway
    spent, problem = gateway.spent(), None
    try:
        await gateway.ping(fresh=fresh)
        if spent >= gateway.budget:
            problem = "the spending limit has been reached"
    except (anthropic.APIError, ConfigError) as e:
        problem = explain(e)
    return {"ready": problem is None, "problem": problem, "spent_usd": spent, "budget_usd": gateway.budget}


@app.get("/api/sheets")
async def list_sheets(request: Request) -> dict[str, Any]:
    state = request.app.state
    return {"sheets": state.store.sheets(), "total_cost_usd": state.gateway.spent()}


@app.post("/api/sheets/upload", status_code=201)
async def upload(request: Request, file: UploadFile = File(), page: int = Form(1, ge=1)) -> dict[str, str]:
    content = await file.read(MAX_UPLOAD + 1)
    if len(content) > MAX_UPLOAD:
        raise HTTPException(413, "The file is larger than 50 MB")
    suffix = next((s for magic, s in KINDS.items() if content.startswith(magic)), None)
    if not suffix:
        raise HTTPException(415, "Upload a PDF, PNG or JPG")
    name = Path(file.filename or "Drawing").name + (f" (page {page})" if page > 1 else "")
    return {"sheet_id": add_sheet(request.app.state.store, request.app.state.jobs, name, content, suffix, page - 1)}


@app.post("/api/sheets/{sheet_id}/extract", status_code=202)
async def extract_again(request: Request, sheet_id: str) -> dict[str, str]:
    """Read the sheet again. Edits, decisions and notes are carried over."""
    if need_sheet(request, sheet_id)["status"] == "processing":
        raise HTTPException(409, "This sheet is already being read")
    request.app.state.jobs.start(sheet_id)
    return {"sheet_id": sheet_id}


@app.delete("/api/sheets/{sheet_id}", status_code=204)
async def delete_sheet(request: Request, sheet_id: str) -> None:
    if need_sheet(request, sheet_id)["status"] == "processing":
        raise HTTPException(409, "Wait for this sheet to finish first")
    request.app.state.store.delete_sheet(sheet_id)
    shutil.rmtree(sheet_dir(sheet_id), ignore_errors=True)


@app.get("/api/sheets/{sheet_id}/events")
async def events(request: Request, sheet_id: str) -> StreamingResponse:
    need_sheet(request, sheet_id)
    jobs, store = request.app.state.jobs, request.app.state.store

    async def stream():
        sent = 0
        while not await request.is_disconnected():
            log_ = jobs.events[sheet_id]
            for event in log_[sent:]:
                yield f"data: {json.dumps(event)}\n\n"
                if event["stage"] in ("done", "failed"):
                    return
            sent = len(log_)
            sheet = store.sheet(sheet_id)
            if not sheet or (sheet["status"] != "processing" and not log_):
                failed = not sheet or sheet["status"] == "failed"
                yield f"data: {json.dumps({'stage': 'failed' if failed else 'done', 'message': (sheet or {}).get('error') or 'Ready to review', 'progress': 1.0})}\n\n"
                return
            await asyncio.sleep(0.3)

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.get("/api/sheets/{sheet_id}")
async def get_sheet(request: Request, sheet_id: str) -> dict[str, Any]:
    sheet, state = need_sheet(request, sheet_id), request.app.state
    items = state.store.items(sheet_id)
    findings = run_checks(items, sheet["anchors"])
    del sheet["anchors"], sheet["file"]
    return {**sheet, "items": items, "qa": findings, "cost_usd": state.gateway.spent(sheet_id), "tokens": state.gateway.tokens(sheet_id)}


@app.get("/api/sheets/{sheet_id}/image")
async def sheet_image(request: Request, sheet_id: str) -> FileResponse:
    need_sheet(request, sheet_id)
    path = sheet_dir(sheet_id) / "view.png"
    if not path.exists():
        raise HTTPException(404, "The drawing is still being rendered")
    return FileResponse(path, headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/sheets/{sheet_id}/crop/{item_id}")
def item_crop(request: Request, sheet_id: str, item_id: str, location: int = 0) -> Response:
    item = need_item(request, item_id)
    if item["sheet_id"] != sheet_id or not 0 <= location < len(item["locations"]):
        raise HTTPException(404, "No position is known for this item")
    return Response(crop(sheet_dir(sheet_id), item["locations"][location]), media_type="image/png")


@app.patch("/api/items/{item_id}")
async def edit_item(request: Request, item_id: str, patch: ItemPatch) -> dict[str, Any]:
    item, store = need_item(request, item_id), request.app.state.store
    fields = patch.model_dump(exclude_none=True)
    if "data" in fields:
        fields["data"] = {**item["data"], **fields["data"]}
    if "data" in fields or "tag" in fields:
        fields["edited"] = 1
    if fields:
        store.update_item(item_id, **fields)
    return store.item(item_id)


@app.post("/api/sheets/{sheet_id}/review", status_code=204)
async def review_many(request: Request, sheet_id: str, body: BulkReview) -> None:
    need_sheet(request, sheet_id)
    request.app.state.store.review_items(sheet_id, body.ids, body.review_status)


@app.post("/api/sheets/{sheet_id}/items", status_code=201)
async def add_item(request: Request, sheet_id: str, new: NewItem) -> dict[str, Any]:
    need_sheet(request, sheet_id)
    box = [max(0, new.x - 0.012), max(0, new.y - 0.017), min(1, new.x + 0.012), min(1, new.y + 0.017)]
    id_, = request.app.state.store.add_items(sheet_id, [{
        "category": new.category, "tag": new.tag.strip(), "data": new.data, "locations": [box], "approximate": 1, "confidence": "high",
        "confidence_reason": "Added by an engineer", "origin": "manual", "review_status": "approved"}])
    return request.app.state.store.item(id_)


@app.get("/api/sheets/{sheet_id}/export.xlsx")
def export(request: Request, sheet_id: str, include_rejected: bool = False) -> Response:
    sheet = need_sheet(request, sheet_id)
    items = request.app.state.store.items(sheet_id)
    book = build_workbook(sheet, items, run_checks(items, sheet["anchors"]), include_rejected=include_rejected)
    name = re.sub(r'[\\/:*?"<>|]', "_", Path(sheet["name"]).stem) + " lists.xlsx"
    return Response(book, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@app.post("/api/sheets/{sheet_id}/chat")
async def chat(request: Request, sheet_id: str, body: ChatRequest) -> dict[str, Any]:
    sheet, state = need_sheet(request, sheet_id), request.app.state
    items = state.store.items(sheet_id)
    history = [t.model_dump() for t in body.history[-8:]]
    while history and history[0]["role"] != "user":
        history.pop(0)
    try:
        return await ChatAgent(state.gateway, sheet, items, run_checks(items, sheet["anchors"]), sheet_dir(sheet_id)).ask(body.question, history)
    except (anthropic.APIError, ConfigError, BudgetExceeded) as e:
        raise HTTPException(503, f"Can't answer right now: {explain(e)}") from e


# Mounted last so it never shadows /api routes.
if STATIC_DIR.is_dir():
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="ui")
