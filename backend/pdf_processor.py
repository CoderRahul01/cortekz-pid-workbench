"""Turn one P&ID page into images, text anchors with exact boxes, and overlapping tiles.

Text comes from the best source the page offers:
  native  real PDF text
  vector  labels drawn as filled outlines: exact boxes from the drawing, then recognition only
  ocr     scans, or outlines that could not be read: full OCR on tiles, upright and rotated
All boxes are [x0, y0, x1, y1], normalized to 0-1 with the origin at the top left.
"""
import argparse
import math
import re
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image, ImageDraw

Box = tuple[float, float, float, float]

MIN_SPANS = 20  # fewer than this means the source is not usable for the sheet
VIEW_DPI, VIEW_MAX_EDGE, OVERVIEW_EDGE = 250, 8192, 1600
OCR_DPI, OCR_TILE, OCR_OVERLAP = 300, 2000, 0.18
MAX_IMAGE_EDGE, MAX_IMAGE_TOKENS, PATCH = 2576, 4784, 28  # Claude high-resolution image limits


@dataclass(frozen=True)
class Span:
    text: str
    bbox: Box
    source: str  # native | vector | ocr
    score: float = 1.0  # recognition score; high does not mean correct


@dataclass(frozen=True)
class Anchor:
    id: str
    text: str
    bbox: Box
    raw_spans: tuple[Span, ...]


@dataclass(frozen=True)
class Tile:
    index: int
    bbox: Box
    anchors: tuple[tuple[Anchor, Box], ...] = field(repr=False)  # anchor, box relative to tile


@dataclass(frozen=True)
class Sheet:
    width_pt: float
    height_pt: float
    text_source: str
    spans: tuple[Span, ...] = field(repr=False)
    anchors: tuple[Anchor, ...] = field(repr=False)
    tiles: tuple[Tile, ...] = field(repr=False)


# ---------- opening and rendering ----------

def open_page(pdf: Path, page_number: int = 0) -> pymupdf.Page:
    try:
        doc = pymupdf.open(pdf)
    except Exception as e:
        raise ValueError(f"Could not open the PDF: {e}") from e
    if doc.needs_pass:
        raise ValueError("This PDF is password protected")
    if not 0 <= page_number < len(doc):
        raise ValueError(f"Page {page_number + 1} does not exist; the PDF has {len(doc)}")
    page = doc[page_number]
    if page.rotation:
        page.remove_rotation()  # keeps the appearance, so every coordinate below is as displayed
    return page


def render(page: pymupdf.Page, clip: Box = (0, 0, 1, 1), *, scale: float) -> Image.Image:
    r = page.rect
    rect = pymupdf.Rect(clip[0] * r.width, clip[1] * r.height, clip[2] * r.width, clip[3] * r.height)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=rect + (r.x0, r.y0, r.x0, r.y0), alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def render_view(page: pymupdf.Page) -> Image.Image:
    return render(page, scale=min(VIEW_DPI / 72, VIEW_MAX_EDGE / max(page.rect.width, page.rect.height)))


def render_overview(page: pymupdf.Page) -> Image.Image:
    return render(page, scale=OVERVIEW_EDGE / max(page.rect.width, page.rect.height))


def render_tile(page: pymupdf.Page, bbox: Box) -> Image.Image:
    """Render at the largest size Claude reads without downscaling."""
    w, h = (bbox[2] - bbox[0]) * page.rect.width, (bbox[3] - bbox[1]) * page.rect.height
    scale = min(MAX_IMAGE_EDGE / max(w, h), math.sqrt(MAX_IMAGE_TOKENS * PATCH**2 / (w * h)))
    # +1: a pixmap can round outward by a pixel.
    while (math.ceil((w * scale + 1) / PATCH) * math.ceil((h * scale + 1) / PATCH) > MAX_IMAGE_TOKENS
           or max(w, h) * scale + 1 > MAX_IMAGE_EDGE):
        scale *= 0.995
    return render(page, bbox, scale=scale)


# ---------- reading text ----------

@lru_cache(maxsize=1)
def _ocr():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(intra_op_num_threads=3, inter_op_num_threads=1)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _native_spans(page: pymupdf.Page) -> list[Span]:
    r, out = page.rect, []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            for s in line["spans"]:
                if text := _clean(s["text"]):
                    out.append(Span(text, _norm(s["bbox"], r), "native"))
    return out


def _is_label(path: dict) -> bool:
    fill, r = path.get("fill"), path["rect"]
    if path["type"] != "f" or not fill or min(fill) > 0.9:  # white fills are masks, not ink
        return False
    if not 1 < max(r.width, r.height) or min(r.width, r.height) > 40:
        return False
    # Arrowheads and boxes have few segments; so does "I", which is tall and thin.
    return len(path["items"]) > 5 or (r.width < 3 and 4 < r.height < 20 and r.height > 3 * r.width)


def _vector_spans(page: pymupdf.Page) -> list[Span]:
    labels = [p for p in page.get_drawings() if _is_label(p)]
    if len(labels) < MIN_SPANS:
        return []
    # Redraw the labels alone, so pipes and symbols crossing the text disappear.
    r, zoom = page.rect, 5
    with pymupdf.open() as doc:
        clean = doc.new_page(width=r.width, height=r.height)
        shape, shift = clean.new_shape(), pymupdf.Point(r.x0, r.y0)
        for p in labels:
            for op, *a in p["items"]:
                if op == "l":
                    shape.draw_line(a[0] - shift, a[1] - shift)
                elif op == "c":
                    shape.draw_bezier(*(q - shift for q in a))
                elif op == "re":
                    shape.draw_rect(a[0] - (shift.x, shift.y, shift.x, shift.y))
                elif op == "qu":
                    shape.draw_quad(pymupdf.Quad(*(q - shift for q in a[0])))
            shape.finish(fill=(0, 0, 0), color=None, even_odd=bool(p.get("even_odd")), closePath=True)
        shape.commit()
        image = render(clean, scale=zoom)

    crops, owners = [], []
    best: dict[int, tuple[str, float]] = {}
    for i, p in enumerate(labels):
        b = p["rect"] - (r.x0, r.y0, r.x0, r.y0)
        if len(p["items"]) <= 5:  # a bare upright stroke: "I", which recognition alone reads as "1"
            best[i] = ("I", 0.8)
            continue
        crop = image.crop(tuple(int(v * zoom) for v in (b.x0 - 2, b.y0 - 2, b.x1 + 2, b.y1 + 2)))
        # Short labels such as "LO" are barely taller than wide when turned, so try every
        # direction for them and keep the most confident reading.
        views = [] if b.height > 3 * b.width and b.height > 12 else [crop]
        if b.height > 1.1 * b.width and b.height > 8:
            views += [crop.rotate(-90, expand=True), crop.rotate(90, expand=True)]
        for view in views:
            crops.append(np.array(view)[:, :, ::-1])
            owners.append(i)
    for start in range(0, len(crops), 16):
        for i, (text, score) in zip(owners[start:], _ocr().text_rec(crops[start:start + 16])[0]):
            if float(score) > best.get(i, ("", 0.0))[1]:
                best[i] = (_clean(text), float(score))
    return [Span(t, _norm(labels[i]["rect"], r), "vector", s) for i, (t, s) in sorted(best.items()) if t and s >= 0.7]


def _ocr_spans(page: pymupdf.Page) -> list[Span]:
    upright = render(page, scale=min(OCR_DPI / 72, 10000 / max(page.rect.width, page.rect.height)))
    found = _ocr_pass(upright, vertical=False)
    for text, (x0, y0, x1, y1), score in _ocr_pass(upright.rotate(-90, expand=True), vertical=True):
        found.append((text, (y0, 1 - x1, y1, 1 - x0), score))  # undo the clockwise turn
    kept: list[Span] = []
    for text, box, score in sorted(found, key=lambda f: (-len(f[0]) * f[2])):
        if not any(_overlap(box, k.bbox) > 0.5 for k in kept):
            kept.append(Span(text, box, "ocr", score))
    return kept


def _ocr_pass(image: Image.Image, *, vertical: bool) -> list[tuple[str, Box, float]]:
    w, h = image.size

    def read(origin: tuple[int, int]) -> list[tuple[str, Box, float]]:
        x, y = origin
        x1, y1 = min(w, x + OCR_TILE), min(h, y + OCR_TILE)
        pixels = np.array(image.crop((x, y, x1, y1)))[:, :, ::-1]
        if pixels.std() < 3:
            return []
        out = []
        for quad, text, score in _ocr()(pixels)[0] or []:
            xs, ys = [p[0] for p in quad], [p[1] for p in quad]
            a, b, c, d = min(xs), min(ys), max(xs), max(ys)
            text = _clean(text)
            # Text cut by an inner tile edge is read whole in the neighbouring tile.
            cut = (x and a < 4) or (y and b < 4) or (x1 < w and c > x1 - x - 4) or (y1 < h and d > y1 - y - 4)
            sideways = d - b > 1.5 * (c - a) and len(text) > 1
            if not text or cut or sideways or (vertical and c - a < 1.3 * (d - b)):
                continue
            out.append((text, ((x + a) / w, (y + b) / h, (x + c) / w, (y + d) / h), float(score)))
        return out

    step = int(OCR_TILE * (1 - OCR_OVERLAP))
    origins = [(x, y) for y in _starts(h, step) for x in _starts(w, step)]
    _ocr()  # load once, before the workers need it
    with ThreadPoolExecutor(2) as pool:
        return [item for part in pool.map(read, origins) for item in part]


def _starts(length: int, step: int) -> range:
    return range(0, max(1, length - int(OCR_TILE * OCR_OVERLAP)), step)


def read_spans(page: pymupdf.Page) -> tuple[str, list[Span]]:
    native = _native_spans(page)
    vector = _vector_spans(page)
    if sum(len(s.text) > 1 for s in vector) >= MIN_SPANS:
        # Some drawings mix both: a real-text title block around outlined labels.
        extra = [v for v in vector if not any(_overlap(v.bbox, n.bbox) > 0.3 for n in native)]
        if len(native) < MIN_SPANS or len(extra) >= MIN_SPANS:
            return ("native+vector" if native else "vector"), native + extra
    if len(native) >= MIN_SPANS:
        return "native", native
    ocr = [o for o in _ocr_spans(page) if not any(_overlap(o.bbox, n.bbox) > 0.3 for n in native)]
    return ("native+ocr" if native else "ocr"), native + ocr


# ---------- anchors and tiles ----------

LETTERS, NUMBER = re.compile(r"[A-Z]{1,5}"), re.compile(r"\d{2,6}[A-Z]{0,2}(?:[/-][A-Z0-9]{1,3})?")


def build_anchors(spans: Iterable[Span], width: float, height: float) -> list[Anchor]:
    """Join a bubble's letters with the number directly below them; keep every other span as is."""
    spans = list(spans)

    def geometry(s: Span) -> tuple[float, float, float]:
        x0, y0, x1, y1 = s.bbox
        return (x0 + x1) / 2 * width, (y0 + y1) / 2 * height, (y1 - y0) * height

    numbers = [i for i, s in enumerate(spans) if NUMBER.fullmatch(s.text)]
    pairs = []
    for i, s in enumerate(spans):
        if not LETTERS.fullmatch(s.text):
            continue
        x, y, h = geometry(s)
        for j in numbers:
            nx, ny, nh = geometry(spans[j])
            size = max(h, nh)
            if abs(nx - x) < 0.8 * size and 0.8 * size < ny - y < 2.6 * size and 0.5 < nh / h < 2:
                pairs.append((ny - y + abs(nx - x), i, j))
    groups, used = [], set()
    for _, i, j in sorted(pairs):
        if i not in used and j not in used:
            used |= {i, j}
            groups.append((f"{spans[i].text}-{spans[j].text}", (spans[i], spans[j])))
    groups += [(s.text, (s,)) for i, s in enumerate(spans) if i not in used]
    groups.sort(key=lambda g: (round(g[1][0].bbox[1], 2), g[1][0].bbox[0]))
    return [Anchor(f"A{n:03d}", text, union(s.bbox for s in members), members)
            for n, (text, members) in enumerate(groups, 1)]


def build_tiles(anchors: Iterable[Anchor], width: float, height: float, overlap: float = 0.18) -> list[Tile]:
    """Six tiles, 3x2 along the long side, each sharing `overlap` of itself with its neighbour."""
    cols, rows = (3, 2) if width >= height else (2, 3)
    w, h = 1 / (cols - (cols - 1) * overlap), 1 / (rows - (rows - 1) * overlap)
    anchors, tiles = list(anchors), []
    for row in range(rows):
        for col in range(cols):
            x, y = col * w * (1 - overlap), row * h * (1 - overlap)
            inside = tuple(
                (a, ((a.bbox[0] - x) / w, (a.bbox[1] - y) / h, (a.bbox[2] - x) / w, (a.bbox[3] - y) / h))
                for a in anchors
                if x <= (a.bbox[0] + a.bbox[2]) / 2 <= x + w and y <= (a.bbox[1] + a.bbox[3]) / 2 <= y + h
            )
            tiles.append(Tile(len(tiles), (x, y, min(1.0, x + w), min(1.0, y + h)), inside))
    return tiles


def process_page(page: pymupdf.Page) -> Sheet:
    source, spans = read_spans(page)
    w, h = page.rect.width, page.rect.height
    anchors = build_anchors(spans, w, h)
    return Sheet(w, h, source, tuple(spans), tuple(anchors), tuple(build_tiles(anchors, w, h)))


# ---------- boxes ----------

def _norm(b, page_rect) -> Box:
    w, h = page_rect.width, page_rect.height
    return tuple(min(1.0, max(0.0, v)) for v in (
        (b[0] - page_rect.x0) / w, (b[1] - page_rect.y0) / h, (b[2] - page_rect.x0) / w, (b[3] - page_rect.y0) / h))


def union(boxes: Iterable[Box]) -> Box:
    xs0, ys0, xs1, ys1 = zip(*boxes)
    return min(xs0), min(ys0), max(xs1), max(ys1)


def _overlap(a: Box, b: Box) -> float:
    """Shared area as a fraction of the smaller box."""
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    return w * h / max(1e-12, min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])))


def main() -> None:
    parser = argparse.ArgumentParser(description="Read a P&ID's text and save an annotated image. Makes no Claude calls.")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    page = open_page(args.pdf)
    sheet = process_page(page)
    image = render(page, scale=3200 / max(sheet.width_pt, sheet.height_pt))
    draw = ImageDraw.Draw(image)
    for a in sheet.anchors:
        box = [v * s for v, s in zip(a.bbox, image.size * 2)]
        draw.rectangle([box[0] - 3, box[1] - 3, box[2] + 3, box[3] + 3],
                       outline=(0, 150, 190) if len(a.raw_spans) > 1 else (235, 140, 0), width=2)
    image.save(args.out)
    merged = sum(len(a.raw_spans) > 1 for a in sheet.anchors)
    print(f"text source: {sheet.text_source} | spans: {len(sheet.spans)} | anchors: {len(sheet.anchors)} "
          f"({merged} merged bubbles) | per tile: {[len(t.anchors) for t in sheet.tiles]}")


if __name__ == "__main__":
    main()
