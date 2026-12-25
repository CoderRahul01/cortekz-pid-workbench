"""SQLite storage for sheets and their list items."""
import json
import sqlite3
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

SHEET_JSON = ("plan", "anchors", "warnings", "report")
ITEM_JSON = ("data", "locations", "source_text")
SCHEMA = """
CREATE TABLE IF NOT EXISTS sheets (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, file TEXT NOT NULL, page INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'processing', error TEXT, text_source TEXT,
    plan TEXT NOT NULL DEFAULT '{}', anchors TEXT NOT NULL DEFAULT '[]', warnings TEXT NOT NULL DEFAULT '[]',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY, sheet_id TEXT NOT NULL REFERENCES sheets(id) ON DELETE CASCADE, position INTEGER NOT NULL,
    category TEXT NOT NULL, tag TEXT NOT NULL, data TEXT NOT NULL, locations TEXT NOT NULL,
    approximate INTEGER NOT NULL DEFAULT 0, confidence TEXT NOT NULL, confidence_reason TEXT NOT NULL,
    source_text TEXT NOT NULL DEFAULT '[]', origin TEXT NOT NULL DEFAULT 'ai',
    review_status TEXT NOT NULL DEFAULT 'pending', engineer_note TEXT NOT NULL DEFAULT '', edited INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS items_by_sheet ON items(sheet_id, position);
"""


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            db.executescript(SCHEMA)
            if "report" not in {r["name"] for r in db.execute("PRAGMA table_info(sheets)")}:
                db.execute("ALTER TABLE sheets ADD COLUMN report TEXT NOT NULL DEFAULT '{}'")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    def _all(self, sql: str, args: tuple = (), decode: tuple = ()) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            return [{k: json.loads(r[k]) if k in decode else r[k] for k in r.keys()} for r in db.execute(sql, args)]

    def _update(self, table: str, id_: str, fields: dict[str, Any], as_json: tuple) -> None:
        # Column names come from this code, never from a request.
        values = [json.dumps(v) if k in as_json else v for k, v in fields.items()]
        with closing(self._connect()) as db, db:
            db.execute(f"UPDATE {table} SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?", (*values, id_))

    def add_sheet(self, name: str, file: str, page: int = 0) -> str:
        id_ = uuid.uuid4().hex[:12]
        with closing(self._connect()) as db, db:
            db.execute("INSERT INTO sheets (id, name, file, page) VALUES (?,?,?,?)", (id_, name, file, page))
        return id_

    def sheets(self) -> list[dict[str, Any]]:
        return self._all(
            """SELECT s.id, s.name, s.page, s.status, s.error, s.created_at, COUNT(i.id) AS items,
                      COALESCE(SUM(i.review_status = 'approved'), 0) AS approved
               FROM sheets s LEFT JOIN items i ON i.sheet_id = s.id GROUP BY s.id ORDER BY s.created_at, s.rowid""")

    def sheet(self, id_: str) -> dict[str, Any] | None:
        return next(iter(self._all("SELECT * FROM sheets WHERE id = ?", (id_,), SHEET_JSON)), None)

    def update_sheet(self, id_: str, **fields: Any) -> None:
        self._update("sheets", id_, fields, SHEET_JSON)

    def delete_sheet(self, id_: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM sheets WHERE id = ?", (id_,))

    def items(self, sheet_id: str) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM items WHERE sheet_id = ? ORDER BY position", (sheet_id,), ITEM_JSON)

    def item(self, id_: str) -> dict[str, Any] | None:
        return next(iter(self._all("SELECT * FROM items WHERE id = ?", (id_,), ITEM_JSON)), None)

    def update_item(self, id_: str, **fields: Any) -> None:
        self._update("items", id_, fields, ITEM_JSON)

    def review_items(self, sheet_id: str, ids: list[str], status: str) -> None:
        with closing(self._connect()) as db, db:
            db.executemany("UPDATE items SET review_status = ? WHERE id = ? AND sheet_id = ?", [(status, i, sheet_id) for i in ids])

    def add_items(self, sheet_id: str, items: list[dict[str, Any]], *, replace: bool = False) -> list[str]:
        ids = [uuid.uuid4().hex[:12] for _ in items]
        with closing(self._connect()) as db, db:
            if replace:
                db.execute("DELETE FROM items WHERE sheet_id = ?", (sheet_id,))
            start = db.execute("SELECT COALESCE(MAX(position), -1) + 1 FROM items WHERE sheet_id = ?", (sheet_id,)).fetchone()[0]
            for n, (id_, item) in enumerate(zip(ids, items)):
                row = {k: json.dumps(v) if k in ITEM_JSON else v for k, v in item.items()}
                row |= {"id": id_, "sheet_id": sheet_id, "position": start + n}
                db.execute(f"INSERT INTO items ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
        return ids
