from pathlib import Path

import pymupdf
import pytest

from backend.pdf_processor import (
    MAX_IMAGE_EDGE, MAX_IMAGE_TOKENS, PATCH, Span, build_anchors, build_tiles, open_page, process_page, render, render_tile,
)

SAMPLE = Path(__file__).resolve().parents[2] / "P&ID.pdf"


def span(text, cx, cy, h=0.01):
    w = 0.006 * len(text)
    return Span(text, (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2), "native")


def tags(sheet):
    return {a.text for a in sheet.anchors if len(a.raw_spans) == 2}


def test_bubble_halves_merge_and_keep_their_spans():
    anchor, = build_anchors([span("LT", 0.5, 0.5), span("30121", 0.5, 0.515)], 1000, 1000)
    assert anchor.text == "LT-30121"
    assert [s.text for s in anchor.raw_spans] == ["LT", "30121"]
    assert anchor.bbox[1] == pytest.approx(0.495) and anchor.bbox[3] == pytest.approx(0.52)


def test_adjacent_bubbles_do_not_swap_numbers():
    spans = [span("PI", 0.50, 0.5), span("101", 0.50, 0.515), span("TI", 0.53, 0.5), span("202", 0.53, 0.515)]
    assert {a.text for a in build_anchors(spans, 1000, 1000)} == {"PI-101", "TI-202"}


def test_number_beside_or_far_below_is_not_merged():
    spans = [span("FC", 0.5, 0.5), span("101", 0.56, 0.5), span("202", 0.5, 0.56)]
    assert len(build_anchors(spans, 1000, 1000)) == 3


@pytest.mark.parametrize("size,grid", [((1600, 1000), (3, 2)), ((1000, 1600), (2, 3))])
def test_tiles_cover_the_sheet_with_18_percent_overlap(size, grid):
    anchors = build_anchors([span("X1", x / 10 + 0.05, y / 10 + 0.05) for x in range(10) for y in range(10)], *size)
    tiles = build_tiles(anchors, *size)
    assert len(tiles) == 6
    assert {a.id for t in tiles for a, _ in t.anchors} == {a.id for a in anchors}
    a, b = tiles[0].bbox, tiles[1].bbox
    assert (a[2] - b[0]) / (a[2] - a[0]) == pytest.approx(0.18)
    assert tiles[-1].bbox[2:] == pytest.approx((1, 1))
    assert len({t.bbox[0] for t in tiles}) == grid[0]


def test_tile_image_fits_claude_limits():
    page = open_page(SAMPLE)
    for tile in build_tiles([], page.rect.width, page.rect.height):
        w, h = render_tile(page, tile.bbox).size
        assert max(w, h) <= MAX_IMAGE_EDGE and -(-w // PATCH) * -(-h // PATCH) <= MAX_IMAGE_TOKENS
        assert w * h > 0.9 * MAX_IMAGE_TOKENS * PATCH**2


def test_outlined_text_is_read_from_the_drawing():
    sheet = process_page(open_page(SAMPLE))
    assert sheet.text_source == "vector"
    assert len({t for t in tags(sheet) if not t.startswith("I-")}) == 54
    assert sum(a.text.startswith("I-") for a in sheet.anchors) == 11  # interlock diamonds
    texts = [a.text for a in sheet.anchors]
    assert (texts.count("LO"), texts.count("LC")) == (3, 1)  # two of these are vertical
    assert {"LT-30121", "PSHH-30102", "ZSH-30122"} <= tags(sheet)
    assert '4"-DC-20-30119-BC01' in {a.text for a in sheet.anchors}


def native_pdf(path, rotation=0):
    doc = pymupdf.open()
    page = doc.new_page(width=1200, height=800)
    for i in range(12):
        page.insert_text((60 + 90 * i, 400), "FT", fontsize=10)
        page.insert_text((56 + 90 * i, 412), str(1000 + i), fontsize=10)
    page.set_rotation(rotation)
    doc.save(path)
    return path


def test_native_text_is_used_when_present(tmp_path):
    sheet = process_page(open_page(native_pdf(tmp_path / "n.pdf")))
    assert sheet.text_source == "native" and len(tags(sheet)) == 12


def test_rotated_page_boxes_match_what_is_displayed(tmp_path):
    page = open_page(native_pdf(tmp_path / "r.pdf", rotation=90))
    assert page.rect.height > page.rect.width
    for a in process_page(page).anchors:
        ink = render(page, a.bbox, scale=3).convert("L")
        assert ink.getextrema()[0] < 128, f"{a.text}: no ink inside its box"


def test_scanned_pdf_falls_back_to_ocr(tmp_path):
    scan = pymupdf.open()
    src = open_page(SAMPLE)
    image = render(src, scale=200 / 72)
    image.save(tmp_path / "s.png")
    scan.new_page(width=src.rect.width, height=src.rect.height).insert_image(src.rect, filename=tmp_path / "s.png")
    scan.save(tmp_path / "s.pdf")
    scanned, exact = process_page(open_page(tmp_path / "s.pdf")), process_page(src)
    interlocks = [sum(a.text.startswith("I-") for a in x.anchors) for x in (scanned, exact)]
    print("interlocks scan/exact", interlocks)
    assert scanned.text_source == "ocr"
    found = tags(scanned) & tags(exact)
    print("scan bubbles", len(found), "of", len(tags(exact)), "missing", sorted(tags(exact) - found), "extra", sorted(tags(scanned) - tags(exact)))
    lines = lambda s: {a.text for a in s.anchors if a.text.count("-") == 4}
    print("scan lines", len(lines(scanned) & lines(exact)), "of", len(lines(exact)), "missing", sorted(lines(exact) - lines(scanned)))
    assert len(found) >= 45


def test_unreadable_pdf_has_a_clear_error(tmp_path):
    (tmp_path / "bad.pdf").write_bytes(b"nope")
    with pytest.raises(ValueError, match="Could not open"):
        open_page(tmp_path / "bad.pdf")
