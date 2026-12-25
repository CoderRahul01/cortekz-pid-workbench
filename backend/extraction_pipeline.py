"""Sheet to lists: plan, read tiles, reconcile and ground, then audit what was missed.

If Claude cannot be reached, the labels read from the drawing still become draft rows,
clearly marked as unchecked.
"""
import argparse
import asyncio
import base64
import io
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import Any

import anthropic
from PIL import Image, ImageDraw

from backend import prompts
from backend.ai_gateway import BudgetExceeded, Gateway, ModelOutputError
from backend.config import FAST_MODEL, VISION_MODEL, ConfigError
from backend.isa import classify, describe, normalize, valve_type
from backend.models import SheetPlan, TileExtraction, Verdicts
from backend.pdf_processor import Anchor, Box, Sheet, open_page, process_page, render_overview, render_tile, render_view

Progress = Callable[[str, str, float], None]
GROUPS = {"instruments": "instrument", "lines": "line", "valves": "valve", "equipment": "equipment"}
UNAVAILABLE = (anthropic.APIError, ConfigError, BudgetExceeded)
MAX_AUDIT = 32
Image.MAX_IMAGE_PIXELS = 120_000_000


# ---------- page preparation: runs in its own process because PyMuPDF is not thread safe ----------

def prepare(pdf: str, page_number: int, out: str) -> Sheet:
    page, folder = open_page(Path(pdf), page_number), Path(out)
    folder.mkdir(parents=True, exist_ok=True)
    render_view(page).save(folder / "view.png")
    render_overview(page).save(folder / "overview.png")
    sheet = process_page(page)
    for tile in sheet.tiles:
        render_tile(page, tile.bbox).save(folder / f"tile{tile.index}.png")
    return sheet


@lru_cache(maxsize=2)
def _view(path: str, _mtime: float) -> Image.Image:
    image = Image.open(path).convert("RGB")
    image.load()
    return image


def crop(folder: Path, box: Box, context: float = 1.0, max_edge: int = 900) -> bytes:
    """PNG around a box, with `context` times its larger side added on every side."""
    path = folder / "view.png"
    image = _view(str(path), path.stat().st_mtime)
    w, h = image.size
    x0, y0, x1, y1 = box[0] * w, box[1] * h, box[2] * w, box[3] * h
    pad = max(60.0, context * min(max(x1 - x0, y1 - y0), 400))
    part = image.crop((max(0, int(x0 - pad)), max(0, int(y0 - pad)), min(w, int(x1 + pad)), min(h, int(y1 + pad))))
    scale = min(2.5, max_edge / max(part.size))
    part = part.resize((max(1, int(part.width * scale)), max(1, int(part.height * scale))), Image.LANCZOS)
    buffer = io.BytesIO()
    part.save(buffer, "PNG")
    return buffer.getvalue()


def image_block(png: bytes) -> dict[str, Any]:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(png).decode()}}


# ---------- grounding ----------

def ground(tag: str, category: str, cited: list[Anchor], anchors: list[Anchor], page: tuple[float, float]):
    """Return (locations, source text, confidence, reason). Boxes only ever come from text on the drawing."""
    want = normalize(tag)
    exact = [a for a in anchors if want and normalize(a.text) == want]
    if exact:
        weak = min(s.score for a in exact for s in a.raw_spans)
        level, why = "high", "Claude's tag matches text on the drawing"
        if category in ("instrument", "line") and classify(tag) != category:
            level, why = "medium", why + ", but its format is unusual for this list"
        elif weak < 0.85:
            level, why = "medium", why + f", but that text was hard to read ({weak:.0%})"
        return [_pad(a, category, page) for a in exact], [a.text for a in exact], level, why
    if not want and cited:
        return [_pad(cited[0], category, page)], [a.text for a in cited], "medium", "No tag on the drawing; located by its nearest label"
    close = sorted(cited, key=lambda a: -SequenceMatcher(None, want, normalize(a.text)).ratio())
    if close and SequenceMatcher(None, want, normalize(close[0].text)).ratio() >= 0.5:
        return [_pad(close[0], category, page)], [close[0].text], "low", f'Claude read "{tag}", the text reader "{close[0].text}"'
    if cited:
        return [_pad(cited[0], category, page)], [a.text for a in cited], "low", "The tag was not found in the drawing's text"
    return [], [], "low", "No matching text on the drawing"


def _pad(a: Anchor, category: str, page: tuple[float, float]) -> Box:
    x0, y0, x1, y1 = a.bbox
    w, h = (x1 - x0) * page[0], (y1 - y0) * page[1]
    if category == "instrument" and len(a.raw_spans) > 1:  # grow to the bubble around the two lines
        px = py = 1.05 * h
        px, py = max(px - w / 2, 0.1 * h), py - h / 2
    else:
        px = py = 0.35 * min(w, h)
    return max(0.0, x0 - px / page[0]), max(0.0, y0 - py / page[1]), min(1.0, x1 + px / page[0]), min(1.0, y1 + py / page[1])


def _near(a: Box, b: Box, page: tuple[float, float]) -> bool:
    """Same symbol seen in two tiles: the centres lie inside each other's (slightly grown) box."""
    dx = abs(a[0] + a[2] - b[0] - b[2]) / 2 * page[0]
    dy = abs(a[1] + a[3] - b[1] - b[3]) / 2 * page[1]
    return (dx < max(8, 0.5 * max(a[2] - a[0], b[2] - b[0]) * page[0])
            and dy < max(8, 0.5 * max(a[3] - a[1], b[3] - b[1]) * page[1]))


# ---------- reconciliation ----------

def reconcile(found: list[dict[str, Any]], sheet: Sheet) -> list[dict[str, Any]]:
    """Merge the same item seen in several tiles into one row with every place it appears."""
    page = (sheet.width_pt, sheet.height_pt)
    by_id = {a.id: a for a in sheet.anchors}
    tagged: dict[tuple[str, str], dict[str, Any]] = {}
    untagged: list[dict[str, Any]] = []
    for f in found:
        cited = [by_id[i] for i in f["anchor_ids"] if i in by_id]
        locations, source, level, why = ground(f["tag"], f["category"], cited, list(sheet.anchors), page)
        approximate = False
        if not locations and f.get("symbol"):
            locations, approximate, why = [f["symbol"]], True, why + "; position estimated by Claude"
        row = {"category": f["category"], "tag": f["tag"].strip(), "data": dict(f["data"]), "locations": locations,
               "approximate": approximate, "confidence": level, "confidence_reason": why, "source_text": source,
               "origin": f.get("origin", "ai"), "_symbol": f.get("symbol"), "_ids": set(f["anchor_ids"])}
        if normalize(row["tag"]):
            key = (row["category"], normalize(row["tag"]))
            if key in tagged:
                _merge(tagged[key], row, page)
            else:
                tagged[key] = row
        else:
            twin = next((u for u in untagged if u["category"] == row["category"] and _same_symbol(u, row, page)), None)
            if twin:
                _merge(twin, row, page)
            else:
                untagged.append(row)
    for n, row in enumerate(untagged, 1):
        row["tag"] = f"NO-TAG-{n:02d}"
    order = {"instrument": 0, "line": 1, "valve": 2, "equipment": 3, "nozzle": 4}
    rows = [*sorted(tagged.values(), key=lambda r: (order[r["category"]], r["tag"])), *untagged]
    return [{k: v for k, v in r.items() if not k.startswith("_")} for r in sorted(rows, key=lambda r: order[r["category"]])]


def _same_symbol(a: dict, b: dict, page: tuple[float, float]) -> bool:
    if a["_symbol"] and b["_symbol"]:  # one size label can serve two valves, so compare symbols first
        return _near(a["_symbol"], b["_symbol"], page)
    return bool(a["_ids"] & b["_ids"])


def _merge(kept: dict, new: dict, page: tuple[float, float]) -> None:
    for k, v in new["data"].items():
        old = kept["data"].get(k, "")
        if old in ("", "Unknown") or (v not in ("", "Unknown") and isinstance(v, str) and len(v) > len(old)):
            kept["data"][k] = v
    if kept["approximate"] and not new["approximate"] and new["locations"]:
        for k in ("locations", "approximate", "confidence", "confidence_reason", "source_text"):
            kept[k] = new[k]
    elif not new["approximate"]:
        kept["locations"] += [b for b in new["locations"] if not any(_near(b, k, page) for k in kept["locations"])]


def draft(anchor: Anchor, reason: str) -> dict[str, Any] | None:
    """A row from the label's shape alone, for when Claude has not looked at it."""
    category = classify(anchor.text)
    if not category:
        return None
    data: dict[str, Any] = {}
    if category == "instrument":
        data = describe(anchor.text) | {"mounting_location": "Unknown"}
    elif category == "valve":
        data = {"valve_type": valve_type(anchor.text), "fail_position": "Unknown"}
    elif category == "line":
        data = {"size": anchor.text.split("-")[0]}
    return {"category": category, "tag": anchor.text, "anchor_ids": [anchor.id], "data": data, "origin": "text", "why": reason}


def unused_candidates(rows: list[dict[str, Any]], sheet: Sheet) -> list[Anchor]:
    known = {normalize(r["tag"]) for r in rows} | {normalize(t) for r in rows for t in r["source_text"]}
    out: dict[str, Anchor] = {}
    for a in sheet.anchors:
        if (len(a.raw_spans) > 1 or classify(a.text)) and normalize(a.text) not in known:
            out.setdefault(normalize(a.text), a)
    return list(out.values())


# ---------- the passes ----------

class Pipeline:
    def __init__(self, gateway: Gateway, pool: ProcessPoolExecutor | None = None):
        self.gateway, self._pool = gateway, pool
        self._slots = asyncio.Semaphore(3)

    async def run(self, sheet_id: str, pdf: Path, page_number: int, folder: Path, progress: Progress) -> dict[str, Any]:
        progress("read", "Reading text from the drawing", 0.05)
        work = asyncio.get_running_loop().run_in_executor(self._pool, prepare, str(pdf), page_number, str(folder))
        while not (await asyncio.wait([work], timeout=0.5))[0]:
            if (folder / "overview.png").exists():  # saved after view.png, so the drawing can be shown from here on
                progress("read", "Reading every label. A scan can take a minute or two", 0.1)
                break
        sheet = await work
        progress("read", f"Found {len(sheet.anchors)} labels ({sheet.text_source})", 0.25)
        warnings: list[str] = []
        stopped = False
        plan, found, audited, leftover = None, [], [], []
        try:
            progress("plan", "Understanding the sheet", 0.28)
            plan = await self._plan(sheet_id, sheet, folder)
            found = _from_plan(plan) + await self._tiles(sheet_id, sheet, plan, folder, progress, warnings)
            progress("audit", "Looking for anything missed", 0.88)
            leftover = unused_candidates(reconcile(found, sheet), sheet)
            audited, unchecked = await self._audit(sheet_id, leftover, sheet, folder, warnings)
        except (*UNAVAILABLE, ModelOutputError) as e:
            stopped = True
            warnings.append(f"Claude could not finish this sheet: {explain(e)}. The remaining rows come from the drawing's text only.")
            unchecked = unused_candidates(reconcile(found, sheet), sheet)
        drafts = [d for a in unchecked if (d := draft(a, "Read from the drawing text only; not checked by Claude"))]
        rows = reconcile(found + audited + drafts, sheet)
        for r in rows:
            if r["origin"] == "text":
                r["confidence"], r["confidence_reason"] = "low", "Read from the drawing text only; not checked by Claude"
            elif r["origin"] == "audit" and r["confidence"] == "high":
                r["confidence"], r["confidence_reason"] = "medium", "Missed at first, then confirmed by the completeness audit"
        progress("done", f"{len(rows)} items extracted", 1.0)
        total = len(sheet.tiles)
        areas = 0 if stopped else total - sum(w.startswith("Area ") for w in warnings)
        report = {"ai": "none" if not plan else "partial" if warnings else "full", "labels": len(sheet.anchors), "planned": bool(plan),
                  "areas": [areas, total], "leftover": 0 if stopped else len(leftover), "added": len(audited)}
        return {"items": rows, "report": report, "warnings": warnings, "text_source": sheet.text_source,
                "plan": plan.model_dump(exclude={"equipment", "nozzles"}) if plan else {},
                "anchors": [{"id": a.id, "text": a.text, "bbox": a.bbox} for a in sheet.anchors]}

    async def _plan(self, sheet_id: str, sheet: Sheet, folder: Path) -> SheetPlan:
        labels = "\n".join(f'[{a.id} "{a.text}" @ {a.bbox[0]:.2f},{a.bbox[1]:.2f}]' for a in sheet.anchors)
        return await self.gateway.extract(
            SheetPlan, purpose="plan", sheet_id=sheet_id, model=VISION_MODEL, max_tokens=24000, system=prompts.PLANNER,
            output_config={"effort": "medium"},
            messages=[{"role": "user", "content": [image_block((folder / "overview.png").read_bytes()),
                                                   {"type": "text", "text": f"Labels:\n{labels}"}]}])

    async def _tiles(self, sheet_id, sheet, plan, folder, progress, warnings) -> list[dict[str, Any]]:
        context = "\n".join(filter(None, [
            f"Sheet: {plan.title} ({plan.drawing_number})", plan.summary, f"Tag conventions: {plan.tag_conventions}",
            plan.legend_notes and f"Legend: {plan.legend_notes}",
            f"Equipment: {', '.join(f'{e.tag} {e.name}' for e in plan.equipment)}",
            plan.nozzles and f"Nozzles: {', '.join(f'{n.tag} {n.service}' for n in plan.nozzles)}"]))
        done = 0

        async def one(tile) -> list[dict[str, Any]]:
            nonlocal done
            png = (folder / f"tile{tile.index}.png").read_bytes()
            w, h = Image.open(io.BytesIO(png)).size
            listed = "\n".join(f'[{a.id} "{a.text}" @ {(b[0] + b[2]) / 2 * w:.0f},{(b[1] + b[3]) / 2 * h:.0f}]' for a, b in tile.anchors)
            async with self._slots:
                result = await self.gateway.extract(
                    TileExtraction, purpose=f"tile {tile.index + 1}", sheet_id=sheet_id, model=VISION_MODEL,
                    max_tokens=48000, system=prompts.TILE, output_config={"effort": "medium"},
                    messages=[{"role": "user", "content": [
                        image_block(png), {"type": "text", "text": f"{context}\n\nThis image is {w}x{h} pixels.\nAnchors:\n{listed or 'none'}"}]}])
            done += 1
            progress("tiles", f"Read tile {done} of {len(sheet.tiles)}", 0.35 + 0.5 * done / len(sheet.tiles))
            return _from_tile(result, tile.bbox, (w, h))

        progress("tiles", "Reading the drawing in detail", 0.35)
        results = await asyncio.gather(*(one(t) for t in sheet.tiles), return_exceptions=True)
        found: list[dict[str, Any]] = []
        failures = []
        for tile, r in zip(sheet.tiles, results):
            if isinstance(r, (*UNAVAILABLE, ModelOutputError)):
                failures.append(r)
                warnings.append(f"Area {tile.index + 1} of {len(sheet.tiles)} was not read by Claude: {explain(r)}")
            elif isinstance(r, BaseException):
                raise r
            else:
                found += r
        if len(failures) == len(sheet.tiles):
            raise failures[0]
        return found

    async def _audit(self, sheet_id, candidates, sheet, folder, warnings):
        batches = [candidates[i:i + 8] for i in range(0, min(len(candidates), MAX_AUDIT), 8)]

        async def judge(batch: list[Anchor]) -> Verdicts:
            content = [image_block(crop(folder, a.bbox, context=2.5, max_edge=600)) for a in batch]
            content.append({"type": "text", "text": "Labels:\n" + "\n".join(f'{a.id}: "{a.text}"' for a in batch)})
            async with self._slots:
                return await self.gateway.extract(
                    Verdicts, purpose="audit", sheet_id=sheet_id, model=FAST_MODEL, max_tokens=12000, system=prompts.JUDGE,
                    output_config={"effort": "low"}, messages=[{"role": "user", "content": content}])

        found, settled = [], set()
        for batch, r in zip(batches, await asyncio.gather(*(judge(b) for b in batches), return_exceptions=True)):
            if isinstance(r, (*UNAVAILABLE, ModelOutputError)):
                warnings.append(f"{len(batch)} leftover labels were not double-checked: {explain(r)}")
                continue
            if isinstance(r, BaseException):
                raise r
            ids = {a.id for a in batch}
            for v in r.verdicts:
                if v.anchor_id not in ids:
                    continue
                settled.add(v.anchor_id)
                if v.category != "not_an_item" and v.tag.strip():
                    data = {"notes": v.description}
                    if v.category == "instrument":
                        data |= describe(v.tag) | {"mounting_location": "Unknown"}
                    elif v.category == "valve":
                        data |= {"valve_type": valve_type(v.tag), "fail_position": "Unknown"}
                    found.append({"category": v.category, "tag": v.tag, "anchor_ids": [v.anchor_id], "data": data, "origin": "audit"})
        return found, [a for a in candidates if a.id not in settled]


def _from_plan(plan: SheetPlan) -> list[dict[str, Any]]:
    return [{"category": c, "tag": i.tag, "anchor_ids": i.anchor_ids, "data": i.model_dump(exclude={"tag", "anchor_ids"})}
            for c, group in (("equipment", plan.equipment), ("nozzle", plan.nozzles)) for i in group if i.tag.strip()]


def _from_tile(result: TileExtraction, tile: Box, size: tuple[int, int]) -> list[dict[str, Any]]:
    out = []
    for group, category in GROUPS.items():
        for i in getattr(result, group):
            symbol, raw = None, getattr(i, "symbol_box", [])
            if len(raw) == 4 and 0 <= raw[0] < raw[2] <= size[0] + 1 and 0 <= raw[1] < raw[3] <= size[1] + 1:
                tw, th = tile[2] - tile[0], tile[3] - tile[1]
                symbol = (tile[0] + raw[0] / size[0] * tw, tile[1] + raw[1] / size[1] * th,
                          tile[0] + raw[2] / size[0] * tw, tile[1] + raw[3] / size[1] * th)
            if not i.tag.strip() and category != "valve":
                continue
            out.append({"category": category, "tag": i.tag, "anchor_ids": i.anchor_ids, "symbol": symbol,
                        "data": i.model_dump(exclude={"tag", "anchor_ids", "symbol_box"})})
    return out


def explain(e: BaseException) -> str:
    if isinstance(e, (ConfigError, BudgetExceeded, ModelOutputError)):
        return str(e)
    if isinstance(e, (anthropic.AuthenticationError, anthropic.PermissionDeniedError)):
        return "the API key was rejected"
    if isinstance(e, anthropic.APIConnectionError):
        return "the Claude endpoint could not be reached"
    if isinstance(e, anthropic.APIStatusError):
        return f"the Claude endpoint returned HTTP {e.status_code}"
    return type(e).__name__


def main() -> None:
    parser = argparse.ArgumentParser(description="Extract one sheet and save an annotated image.")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--page", type=int, default=1)
    parser.add_argument("--out", type=Path, default=Path("data/cli"))
    args = parser.parse_args()
    gateway = Gateway()
    result = asyncio.run(Pipeline(gateway).run("cli", args.pdf, args.page - 1, args.out, lambda s, m, p: print(f"{p:4.0%} {m}")))
    from backend.qa_checks import run_checks

    items = [i | {"review_status": "pending"} for i in result["items"]]
    print("items:", dict(Counter(i["category"] for i in items)), "| confidence:", dict(Counter(i["confidence"] for i in items)))
    print("QA findings:", len(run_checks(items, result["anchors"])), f"| cost: ${gateway.spent('cli'):.4f}")
    for w in result["warnings"]:
        print("WARNING:", w)
    image = Image.open(args.out / "view.png").convert("RGB")
    draw = ImageDraw.Draw(image)
    colors = {"instrument": (0, 150, 190), "line": (217, 119, 6), "valve": (5, 150, 105), "equipment": (124, 58, 237), "nozzle": (124, 58, 237)}
    for i in items:
        for b in i["locations"]:
            draw.rectangle([v * s for v, s in zip(b, image.size * 2)], outline=colors[i["category"]], width=5)
    image.save(args.out / "annotated.png")
    print("annotated image:", args.out / "annotated.png")


if __name__ == "__main__":
    main()
