"""The only place this app talks to Claude.

Every request is cached on disk by SHA-256 of its full content, so repeating a run is
free. Token use and USD cost are stored in SQLite, and a hard budget stops new calls.
"""
import asyncio
import hashlib
import json
import os
import sqlite3
import tempfile
import time
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

from backend.config import FAST_MODEL, ConfigError, load_credentials, make_client

DATA_DIR = Path(os.environ.get("DATA_DIR") or Path(__file__).resolve().parent.parent / "data")
T = TypeVar("T", bound=BaseModel)

# USD per million tokens: input, output, cache write (5 min), cache read.
PRICES = {
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
}
HAIKU_LONG_PROMPT = (0.50, 2.50, 0.625, 0.05)  # Haiku 5.5 above 100K prompt tokens


class BudgetExceeded(RuntimeError):
    pass


class ModelOutputError(RuntimeError):
    """Claude replied, but not with usable output."""


@dataclass(frozen=True)
class Reply:
    content: list[dict[str, Any]]
    stop_reason: str
    cost_usd: float  # 0 when served from cache
    cached: bool

    @property
    def text(self) -> str:
        return next((b["text"] for b in reversed(self.content) if b["type"] == "text"), "")


def cost_usd(model: str, usage: dict[str, Any]) -> float:
    if model not in PRICES:
        raise ValueError(f"No price configured for {model}")
    fresh, out = usage.get("input_tokens") or 0, usage.get("output_tokens") or 0
    write = usage.get("cache_creation_input_tokens") or 0
    read = usage.get("cache_read_input_tokens") or 0
    prices = PRICES[model]
    if model == "claude-haiku-5-5" and fresh + write + read > 100_000:
        prices = HAIKU_LONG_PROMPT
    return sum(n * p for n, p in zip((fresh, out, write, read), prices)) / 1_000_000


class Gateway:
    def __init__(self, data_dir: Path = DATA_DIR, client: Any = None, budget_usd: float | None = None):
        self._client = client
        self._cache_dir = data_dir / "llm_cache"
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        self._db = data_dir / "app.db"
        self._use_cache = os.environ.get("LLM_CACHE", "1") != "0"
        self._budget = budget_usd if budget_usd is not None else float(os.environ.get("LLM_BUDGET_USD") or 18)
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._output_format_supported = True
        self._own_client = client is None
        self._reach_lock = asyncio.Lock()
        self._reached: tuple[float, Exception | None] = (0.0, None)  # valid until, problem
        with closing(self._connect()) as db, db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS llm_calls (
                    id INTEGER PRIMARY KEY, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    sheet_id TEXT, purpose TEXT NOT NULL, model TEXT NOT NULL, cached INTEGER NOT NULL,
                    input_tokens INTEGER, output_tokens INTEGER, cost_usd REAL NOT NULL, stop_reason TEXT)"""
            )

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self._db, timeout=10)

    @property
    def client(self) -> Any:
        if self._client is None:
            # The SDK backs off exponentially with jitter on 429, 5xx and dropped connections.
            self._client = make_client(load_credentials()).with_options(
                max_retries=5, timeout=anthropic.Timeout(300, connect=8))
        return self._client

    def spent(self, sheet_id: str | None = None) -> float:
        where, args = ("WHERE sheet_id = ?", (sheet_id,)) if sheet_id else ("", ())
        with closing(self._connect()) as db:
            return db.execute(f"SELECT COALESCE(SUM(cost_usd), 0) FROM llm_calls {where}", args).fetchone()[0]

    def tokens(self, sheet_id: str) -> int:
        """Tokens paid for; replies served from cache are not counted."""
        with closing(self._connect()) as db:
            return db.execute("SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM llm_calls WHERE sheet_id = ? AND NOT cached",
                              (sheet_id,)).fetchone()[0]

    @property
    def budget(self) -> float:
        return self._budget

    async def ping(self, *, fresh: bool = False) -> None:
        """Raise within seconds if Claude can't be used, instead of after every retry. Costs nothing."""
        async with self._reach_lock:
            until, problem = self._reached
            if fresh or time.monotonic() > until:
                problem = None
                try:
                    await self.client.with_options(max_retries=1, timeout=6).models.retrieve(FAST_MODEL)
                except (anthropic.NotFoundError, anthropic.InternalServerError, anthropic.RateLimitError):
                    pass  # it answered; a proxy may not offer this lookup
                except (anthropic.APIError, ConfigError) as e:
                    problem = e
                self._reached = (time.monotonic() + (15 if problem else 60), problem)
        if problem:
            raise problem

    async def call(self, *, purpose: str, sheet_id: str | None = None, **request: Any) -> Reply:
        """Send one Messages API request, or replay it from disk if it was sent before."""
        key = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        path = self._cache_dir / f"{key}.json"
        async with self._locks[key]:  # identical concurrent requests pay once
            if self._use_cache and path.exists():
                saved = json.loads(path.read_text())
                self._record(sheet_id, purpose, request["model"], saved, 0.0, cached=True)
                return Reply(saved["content"], saved["stop_reason"], 0.0, True)

            spent = self.spent()
            if spent >= self._budget:
                raise BudgetExceeded(f"Claude budget reached: ${spent:.2f} of ${self._budget:.2f} spent")
            if self._own_client:  # after the cache, so saved replies still work offline
                await self.ping()
            async with self.client.messages.stream(**request) as stream:
                message = (await stream.get_final_message()).model_dump(mode="json", exclude_none=True)
            cost = cost_usd(request["model"], message["usage"])
            self._record(sheet_id, purpose, request["model"], message, cost, cached=False)
            if self._use_cache and message["stop_reason"] in ("end_turn", "tool_use"):
                _write_atomic(path, json.dumps(message))
            return Reply(message["content"], message["stop_reason"], cost, False)

    async def extract(self, schema: type[T], *, attempts: int = 2, **request: Any) -> T:
        """Get a reply that validates against `schema`, retrying with the error if it does not."""
        json_schema = anthropic.transform_schema(schema)
        messages, problem = request.pop("messages"), ""
        for _ in range(attempts):
            turn = list(messages)
            if problem:
                turn.append({"role": "user", "content": f"A previous attempt was unusable: {problem}. Return complete, valid JSON."})
            reply = await self._structured_call(json_schema, turn, request)
            if reply.stop_reason == "refusal":
                raise ModelOutputError("Claude declined this request")
            if reply.stop_reason != "end_turn":
                problem = f"the reply stopped early ({reply.stop_reason})"
                continue
            try:
                return schema.model_validate_json(_strip_fence(reply.text))
            except ValidationError as e:
                problem = "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:5])
        raise ModelOutputError(f"No valid output after {attempts} attempts: {problem}")

    async def _structured_call(self, schema: dict, messages: list, request: dict) -> Reply:
        if self._output_format_supported:
            config = {**request.get("output_config", {}), "format": {"type": "json_schema", "schema": schema}}
            try:
                return await self.call(**{**request, "messages": messages, "output_config": config})
            except anthropic.BadRequestError as e:
                # A proxy may not pass this field through; any other 400 is a real error.
                if not any(word in str(e) for word in ("output_config", "json_schema")):
                    raise
                self._output_format_supported = False
        note = f"Reply with only a JSON object matching this JSON Schema:\n{json.dumps(schema)}"
        return await self.call(**{**request, "messages": [*messages, {"role": "user", "content": note}]})

    def _record(self, sheet_id, purpose, model, message, cost, *, cached: bool) -> None:
        usage = message.get("usage", {})
        with closing(self._connect()) as db, db:
            db.execute(
                "INSERT INTO llm_calls (sheet_id, purpose, model, cached, input_tokens, output_tokens, cost_usd, stop_reason)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (sheet_id, purpose, model, cached, usage.get("input_tokens"), usage.get("output_tokens"), cost, message["stop_reason"]),
            )


def _strip_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0]
    return text


def _write_atomic(path: Path, text: str) -> None:
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False, suffix=".tmp") as f:
        f.write(text)
    os.replace(f.name, path)
