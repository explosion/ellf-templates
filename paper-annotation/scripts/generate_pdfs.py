"""Generate printable PDFs from a JSONL file of texts, for annotation with
highlighter pens.

Every page has:
- four ArUco markers in the corners, so a photo or scan of the page can be
  straightened again,
- a QR code with the batch and page ID, so pages can be scanned in any order,
- a legend with one empty box per label: swipe each highlighter through its box
  once, so the colors on that page can be calibrated,
- the texts, with a small number in the margin, and a footer that maps each
  number to the text's meta.

Next to the PDF, the script writes a layout JSON file with the position of every
printed character. The processing recipe uses it to map the highlights in a scan
back to character offsets in the original texts, without any OCR.

    python scripts/generate_pdfs.py assets/input/ag-news-sci-tech-500.jsonl output/ \
        --labels assets/labels.json --max-docs 20
"""

import argparse
import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

import cv2
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import Color
from reportlab.lib.pagesizes import A4, letter
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

LAYOUT_VERSION = 1
ARUCO_DICT = "DICT_4X4_50"
# Marker IDs, clockwise from the top left. The processing recipe expects them.
MARKER_IDS = (0, 1, 2, 3)
QR_PREFIX = "ellf-hl"
PAGE_SIZES = {"a4": A4, "letter": letter}
GRAY = Color(0.45, 0.45, 0.45)
# Legend in the page header
BOX_H, MIN_BOX_W, MAX_BOX_W = 4.5 * mm, 9 * mm, 14 * mm
LABEL_GAP, LEGEND_SPACING = 1.5 * mm, 4 * mm
LEGEND_ROW_HEIGHT = BOX_H + 4.5 * mm
LIGHT_GRAY = Color(0.7, 0.7, 0.7)


@dataclass
class Settings:
    font: str = "Helvetica"
    font_size: float = 13.0
    line_height: float = 2.0
    page_size: str = "a4"
    margin_mm: float = 18.0
    marker_mm: float = 12.0
    doc_spacing: float = 1.0
    max_docs: int = 20
    start: int = 0
    swatches: bool = True


@dataclass
class Line:
    start: int  # character offset of the first character in the line
    end: int  # character offset after the last character in the line
    top: float  # top of the character cells, in pt from the top of the page
    bottom: float
    baseline: float
    # x positions of the character boundaries: len == end - start + 1
    x: list[float] = field(default_factory=list)


@dataclass
class Block:
    doc: int  # index into the layout's docs
    tag: str  # number printed in the margin
    lines: list[Line] = field(default_factory=list)


@dataclass
class Page:
    page_id: str
    number: int
    width: float
    height: float
    # Marker corners in pt, from the top left, clockwise per marker
    markers: dict[str, list[list[float]]]
    # Calibration boxes per label: [x0, y0, x1, y1] in pt
    swatches: dict[str, list[float]]
    blocks: list[Block] = field(default_factory=list)
    # QR code with the page ID: [x0, y0, x1, y1] in pt
    qr: list[float] = field(default_factory=list)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("input", type=Path, help="JSONL file with a \"text\" and optional \"meta\" per line")
    parser.add_argument("output_dir", type=Path, help="Directory for the PDF and layout file")
    parser.add_argument("--labels", type=Path, help="Label scheme JSON, for the legend (\"meta\": {\"color\": ...} per label)")
    parser.add_argument("--max-docs", type=int, default=Settings.max_docs, help="Maximum number of texts")
    parser.add_argument("--start", type=int, default=Settings.start, help="Index of the first text, to make the next batch")
    parser.add_argument("--font", default=Settings.font, help="Built-in PDF font name or path to a .ttf file")
    parser.add_argument("--font-size", type=float, default=Settings.font_size, help="Font size in pt")
    parser.add_argument("--line-height", type=float, default=Settings.line_height, help="Line height as a multiple of the font size. Leave room for the pens")
    parser.add_argument("--page-size", choices=sorted(PAGE_SIZES), default=Settings.page_size)
    parser.add_argument("--margin-mm", type=float, default=Settings.margin_mm, help="Page margin in mm")
    parser.add_argument("--no-swatches", action="store_true", help="Leave out the boxes to calibrate the pen colors. The legend with the labels and colors stays")
    parser.add_argument("--name", help="Name of the output files (default: input name and text range)")
    args = parser.parse_args()

    settings = Settings(
        font=args.font,
        font_size=args.font_size,
        line_height=args.line_height,
        page_size=args.page_size,
        margin_mm=args.margin_mm,
        max_docs=args.max_docs,
        start=args.start,
        swatches=not args.no_swatches,
    )
    docs = read_docs(args.input, settings.start, settings.max_docs)
    if not docs:
        raise SystemExit(f"No texts in {args.input} from index {settings.start}")
    labels = read_labels(args.labels) if args.labels else []
    name = args.name or f"{args.input.stem}-{settings.start}-{settings.start + len(docs)}"
    args.output_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = args.output_dir / f"{name}.pdf"
    layout_path = args.output_dir / f"{name}.layout.json"
    layout = render(docs, labels, settings, pdf_path)
    layout_path.write_text(json.dumps(layout, ensure_ascii=False), encoding="utf8")
    n_pages = len(layout["pages"])
    print(f"Wrote {len(docs)} texts on {n_pages} pages to {pdf_path}")
    print(f"Wrote layout of batch {layout['batch']} to {layout_path}")


def read_docs(path: Path, start: int, max_docs: int) -> list[dict[str, Any]]:
    docs = []
    with path.open(encoding="utf8") as f:
        for i, line in enumerate(f):
            if i < start or not line.strip():
                continue
            if len(docs) >= max_docs:
                break
            eg = json.loads(line)
            docs.append({"text": eg["text"], "meta": eg.get("meta", {})})
    return docs


def read_labels(path: Path) -> list[tuple[str, str]]:
    data = json.loads(path.read_text(encoding="utf8"))
    labels = []
    for name, spec in data.items():
        color = (spec.get("meta") or {}).get("color")
        if not color:
            raise SystemExit(f"Label {name} in {path} has no \"meta\": {{\"color\": ...}}")
        labels.append((name, color))
    return labels


def register_font(font: str) -> str:
    if font.lower().endswith(".ttf"):
        name = Path(font).stem
        pdfmetrics.registerFont(TTFont(name, font))
        return name
    pdfmetrics.getFont(font)  # raises if it's not a built-in font
    return font


def batch_id(docs: list[dict[str, Any]], settings: Settings) -> str:
    """The same texts and settings always give the same batch ID."""
    data = json.dumps([docs, asdict(settings)], sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(data.encode("utf8")).hexdigest()[:8]


def wrap(text: str, font: str, size: float, width: float) -> list[tuple[int, int, list[float]]]:
    """Break a text into lines that fit the width. Returns (start, end, x)
    per line, where x holds the character boundaries relative to the line
    start. Whitespace at a line break isn't printed. Newlines start a new
    line."""
    lines = []
    for para_start, para in iter_paragraphs(text):
        # Runs of whitespace and non-whitespace, with their offsets
        runs = []
        i = 0
        while i < len(para):
            j = i
            is_space = para[i].isspace()
            while j < len(para) and para[j].isspace() == is_space:
                j += 1
            runs.append((i, j, is_space))
            i = j
        line_start: Optional[int] = None
        line_end = 0
        line_x: list[float] = [0.0]
        for run_start, run_end, is_space in runs:
            if is_space:
                continue
            word = para[run_start:run_end]
            word_widths = [pdfmetrics.stringWidth(c, font, size) for c in word]
            if line_start is not None:
                gap = para[line_end:run_start]
                gap_widths = [pdfmetrics.stringWidth(" ", font, size) for _ in gap]
                if line_x[-1] + sum(gap_widths) + sum(word_widths) <= width:
                    for w in gap_widths + word_widths:
                        line_x.append(line_x[-1] + w)
                    line_end = run_end
                    continue
                lines.append((para_start + line_start, para_start + line_end, line_x))
                line_start = None
            # Start a new line with this word, breaking words longer than a line
            line_start, line_end, line_x = run_start, run_start, [0.0]
            for k, w in enumerate(word_widths):
                if line_x[-1] + w > width and line_end > line_start:
                    lines.append((para_start + line_start, para_start + line_end, line_x))
                    line_start, line_x = run_start + k, [0.0]
                line_x.append(line_x[-1] + w)
                line_end = run_start + k + 1
        if line_start is not None:
            lines.append((para_start + line_start, para_start + line_end, line_x))
    return lines


def iter_paragraphs(text: str):
    offset = 0
    for para in text.split("\n"):
        if para.strip():
            yield offset, para
        offset += len(para) + 1


def render(docs: list[dict[str, Any]], labels: list[tuple[str, str]], settings: Settings, pdf_path: Path) -> dict[str, Any]:
    font = register_font(settings.font)
    page_w, page_h = PAGE_SIZES[settings.page_size]
    margin = settings.margin_mm * mm
    marker = settings.marker_mm * mm
    size = settings.font_size
    leading = size * settings.line_height
    ascent = pdfmetrics.getAscent(font, size) or size * 0.75
    descent = abs(pdfmetrics.getDescent(font, size) or size * 0.25)
    batch = batch_id(docs, settings)

    # Text area: between the markers, leaving room for the margin numbers
    tag_width = pdfmetrics.stringWidth("00", "Helvetica", 8) + 4 * mm
    text_left = margin + tag_width
    text_right = page_w - margin
    text_width = text_right - text_left
    header_bottom = margin + marker + 6 * mm
    if labels:
        # Same space as the legend gets in draw_header, with the widest page info
        _, rows = legend_rows(labels, legend_width(page_w, margin, marker), settings.swatches)
        header_bottom += (len(rows) - 1) * LEGEND_ROW_HEIGHT
    footer_top = page_h - margin - marker - 4 * mm

    # Lay out all texts first, so the footer can list what's on each page
    wrapped = [wrap(doc["text"], font, size, text_width) for doc in docs]
    pages: list[Page] = []
    page: Optional[Page] = None
    y = 0.0

    def new_page() -> Page:
        number = len(pages) + 1
        p = Page(
            page_id=f"{batch}-{number:03d}",
            number=number,
            width=page_w,
            height=page_h,
            markers={},
            swatches={},
        )
        pages.append(p)
        return p

    for i, lines in enumerate(wrapped):
        tag = str(i + 1)
        needed = len(lines) * leading
        if page is None or (y + needed > footer_top and page.blocks):
            # Start each text on a new page unless it doesn't fit on any page
            page = new_page()
            y = header_bottom
        block = Block(doc=i, tag=tag)
        page.blocks.append(block)
        for start, end, xs in lines:
            if y + leading > footer_top:
                page = new_page()
                y = header_bottom
                block = Block(doc=i, tag=tag)
                page.blocks.append(block)
            baseline = y + (leading + ascent - descent) / 2
            block.lines.append(
                Line(
                    start=start,
                    end=end,
                    top=round(baseline - ascent, 2),
                    bottom=round(baseline + descent, 2),
                    baseline=round(baseline, 2),
                    x=[round(text_left + x, 2) for x in xs],
                )
            )
            y += leading
        y += leading * settings.doc_spacing

    canvas = Canvas(str(pdf_path), pagesize=(page_w, page_h))
    canvas.setTitle(f"Highlighter annotation batch {batch}")
    for p in pages:
        draw_markers(canvas, p, margin, marker)
        draw_header(canvas, p, labels, len(pages), margin, marker, settings.swatches)
        draw_footer(canvas, p, docs, margin, marker)
        canvas.setFont(font, size)
        canvas.setFillColorRGB(0, 0, 0)
        for block in p.blocks:
            doc_text = docs[block.doc]["text"]
            for k, line in enumerate(block.lines):
                canvas.setFont(font, size)
                canvas.drawString(line.x[0], page_h - line.baseline, doc_text[line.start : line.end])
                if k == 0:
                    canvas.setFont("Helvetica", 8)
                    canvas.setFillColor(GRAY)
                    canvas.drawRightString(text_left - 3 * mm, page_h - line.baseline, block.tag)
                    canvas.setFillColorRGB(0, 0, 0)
        canvas.showPage()
    canvas.save()

    return {
        "version": LAYOUT_VERSION,
        "batch": batch,
        "aruco_dict": ARUCO_DICT,
        "marker_ids": list(MARKER_IDS),
        "settings": asdict(settings),
        "labels": [{"label": name, "color": color} for name, color in labels],
        "docs": docs,
        "pages": [asdict(p) for p in pages],
    }


def draw_markers(canvas: Canvas, page: Page, margin: float, size: float) -> None:
    """Draw ArUco markers in the corners and record their corner points."""
    dictionary = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, ARUCO_DICT))
    w, h = page.width, page.height
    positions = [  # top left corner of each marker, from the top of the page
        (margin, margin),
        (w - margin - size, margin),
        (w - margin - size, h - margin - size),
        (margin, h - margin - size),
    ]
    for marker_id, (x0, y0) in zip(MARKER_IDS, positions):
        # 4x4 bits plus a 1-cell black border on each side
        bits = cv2.aruco.generateImageMarker(dictionary, marker_id, 6)
        cell = size / 6
        canvas.setFillColorRGB(0, 0, 0)
        for row in range(6):
            for col in range(6):
                if bits[row, col] == 0:
                    canvas.rect(x0 + col * cell, h - y0 - (row + 1) * cell, cell, cell, stroke=0, fill=1)
        page.markers[str(marker_id)] = [
            [x0, y0],
            [x0 + size, y0],
            [x0 + size, y0 + size],
            [x0, y0 + size],
        ]


def draw_header(canvas: Canvas, page: Page, labels: list[tuple[str, str]], n_pages: int, margin: float, marker: float, swatches: bool = True) -> None:
    w, h = page.width, page.height
    left = margin + marker + 5 * mm
    right = w - margin - marker - 5 * mm
    # QR code with the page ID, left of the top right marker
    qr_size = marker
    qr = QrCodeWidget(f"{QR_PREFIX}:{page.page_id}", barBorder=0)
    x0, y0, x1, y1 = qr.getBounds()
    drawing = Drawing(qr_size, qr_size, transform=[qr_size / (x1 - x0), 0, 0, qr_size / (y1 - y0), 0, 0])
    drawing.add(qr)
    renderPDF.draw(drawing, canvas, right - qr_size, h - margin - qr_size)
    page.qr = [round(right - qr_size, 2), round(margin, 2), round(right, 2), round(margin + qr_size, 2)]
    canvas.setFont("Helvetica", 7)
    canvas.setFillColor(GRAY)
    info_right = right - qr_size - 4 * mm
    page_info = [f"Page {page.number}/{n_pages}", page.page_id]
    canvas.drawRightString(info_right, h - margin - 3 * mm, page_info[0])
    canvas.drawRightString(info_right, h - margin - 6.5 * mm, page_info[1])
    if not labels:
        return
    # Legend, with one calibration box per label: it has to end before the page info
    legend_right = left + legend_width(w, margin, marker)
    if swatches:
        canvas.drawString(left, h - margin - 3 * mm, "Swipe each pen once through its box (optional):")
    widths, rows = legend_rows(labels, legend_right - left, swatches)
    for r, row in enumerate(rows):
        free = legend_right - left - sum(widths[i] + LABEL_GAP for i in row) - LEGEND_SPACING * (len(row) - 1)
        box_w = max(MIN_BOX_W, min(MAX_BOX_W, free / len(row))) if swatches else 0
        x = left
        y_top = margin + 5 * mm + r * LEGEND_ROW_HEIGHT
        for i in row:
            name, color = labels[i]
            canvas.setFont("Helvetica-Bold", 8)
            canvas.setFillColorRGB(0, 0, 0)
            canvas.drawString(x, h - y_top - BOX_H + 1.3 * mm, name)
            canvas.setFont("Helvetica", 6)
            canvas.setFillColor(GRAY)
            canvas.drawString(x, h - y_top - BOX_H - 2.8 * mm, color)
            x += widths[i] + LABEL_GAP
            if swatches:
                canvas.setStrokeColor(LIGHT_GRAY)
                canvas.setLineWidth(0.5)
                canvas.rect(x, h - y_top - BOX_H, box_w, BOX_H, stroke=1, fill=0)
                page.swatches[name] = [round(x, 2), round(y_top, 2), round(x + box_w, 2), round(y_top + BOX_H, 2)]
                x += box_w
            x += LEGEND_SPACING


def legend_width(page_w: float, margin: float, marker: float) -> float:
    """The width of the legend: from the top left marker to the page info
    left of the QR code, which is as wide as the widest page number and ID."""
    left = margin + marker + 5 * mm
    info_right = page_w - margin - marker - 5 * mm - marker - 4 * mm
    info_w = max(pdfmetrics.stringWidth(t, "Helvetica", 7) for t in ("Page 999/999", "ffffffff-999"))
    return info_right - info_w - 5 * mm - left


def legend_rows(labels: list[tuple[str, str]], available: float, swatches: bool) -> tuple[list[float], list[list[int]]]:
    """The width of each label's text, and the labels on each row of the
    legend, so that their boxes are at least the minimum width."""
    widths = [
        max(pdfmetrics.stringWidth(name, "Helvetica-Bold", 8), pdfmetrics.stringWidth(color, "Helvetica", 6))
        for name, color in labels
    ]
    box = MIN_BOX_W if swatches else 0
    rows: list[list[int]] = [[]]
    for i in range(len(labels)):
        row = rows[-1] + [i]
        needed = sum(widths[j] + LABEL_GAP + box for j in row) + LEGEND_SPACING * (len(row) - 1)
        if rows[-1] and needed > available:
            rows.append([i])
        else:
            rows[-1] = row
    return widths, rows


def draw_footer(canvas: Canvas, page: Page, docs: list[dict[str, Any]], margin: float, marker: float) -> None:
    w, h = page.width, page.height
    left = margin + marker + 5 * mm
    right = w - margin - marker - 5 * mm
    entries = []
    for block in page.blocks:
        meta = docs[block.doc]["meta"]
        meta_str = "/".join(str(v) for v in meta.values()) if meta else "-"
        entries.append(f"{block.tag}: {meta_str}")
    canvas.setFont("Helvetica", 6)
    canvas.setFillColor(GRAY)
    # Wrap the entries into lines above the bottom markers' baseline
    lines, current = [], ""
    for entry in entries:
        candidate = f"{current}   {entry}" if current else entry
        if pdfmetrics.stringWidth(candidate, "Helvetica", 6) > right - left and current:
            lines.append(current)
            current = entry
        else:
            current = candidate
    if current:
        lines.append(current)
    # Between the bottom markers, from the top of the markers down
    y = margin + marker - 2.5 * mm
    for line in lines[:4]:
        canvas.drawString(left, y, line)
        y -= 2.8 * mm


if __name__ == "__main__":
    main()
