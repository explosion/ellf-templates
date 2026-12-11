"""Generate printable PDFs from a JSONL file of texts, for annotation with
highlighter pens.

Every page has:
- four ArUco markers in the corners, so a photo or scan of the page can be
  straightened again,
- a QR code with the batch and page ID, so pages can be scanned in any order,
- a legend with one empty box per label: swipe the highlighter you use for the
  label through its box once, so the reader can tell which color is which,
- the texts, with a small number in the margin, and a footer that maps each
  number to the text's meta.

With --spans, the "spans" of each text in the input (Prodigy's format) are
printed as suggestions to correct: a thin gray bracket over the words, with
ticks at the boundaries and the label at its start. They're gray and black
only, so they print in black-and-white draft mode and can't be mistaken for a
highlighter. Annotators cross out wrong spans with a pen (an X on the label
is enough) and highlight missing ones; a highlight over a printed span
replaces it. A highlight crossed out with the pen is dropped, and a text
crossed out as a whole is ignored. The legend then has
a "Cross out" box too, for a line with that pen. Without --spans, any spans in
the input are ignored and the pages are the same as before.

The pages don't name any colors: annotators can use whatever pens they have,
one color per label. Which color stands for which label is set when the scans
are read, and the filled-in boxes calibrate it.

Next to the PDF, the script writes a layout JSON file with the position of every
printed character. The processing recipe uses it to map the highlights in a scan
back to character offsets in the original texts, without any OCR.

    python scripts/generate_pdfs.py assets/input/ag-news-sci-tech-500.jsonl output/ \
        --labels assets/labels.json --max-docs 20
    python scripts/generate_pdfs.py output/predictions.jsonl output/ \
        --labels assets/labels.json --max-docs 20 --spans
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
# Printed suggestions: a bracket this far above the top of the text, with
# ticks this long at the span's boundaries, and the label in this font size
BRACKET_GAP, BRACKET_TICK, SPAN_LABEL_SIZE = 3.6, 2.4, 5.5
# Legend entry with a box for the pen that crosses out suggestions
STRIKE_BOX = "Cross out"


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
    # Calibration box for the crossing-out pen, with --spans: [x0, y0, x1, y1]
    strike_swatch: list[float] = field(default_factory=list)
    # QR code with the page ID: [x0, y0, x1, y1] in pt
    qr: list[float] = field(default_factory=list)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("input", type=Path, help="JSONL file with a \"text\", optional \"meta\" and, for --spans, \"spans\" per line, in Prodigy's format or from `ellf datasets export`")
    parser.add_argument("output_dir", type=Path, help="Directory for the PDF and layout file")
    parser.add_argument("--labels", help="Label scheme JSON or comma-separated labels, for the legend. Pen colors aren't needed: they're set when the scans are read")
    parser.add_argument("--max-docs", type=int, default=Settings.max_docs, help="Maximum number of texts")
    parser.add_argument("--start", type=int, default=Settings.start, help="Index of the first text, to make the next batch")
    parser.add_argument("--font", default=Settings.font, help="Built-in PDF font name or path to a .ttf file")
    parser.add_argument("--font-size", type=float, default=Settings.font_size, help="Font size in pt")
    parser.add_argument("--line-height", type=float, default=Settings.line_height, help="Line height as a multiple of the font size. Leave room for the pens")
    parser.add_argument("--page-size", choices=sorted(PAGE_SIZES), default=Settings.page_size)
    parser.add_argument("--margin-mm", type=float, default=Settings.margin_mm, help="Page margin in mm")
    parser.add_argument("--no-swatches", action="store_true", help="Leave out the boxes to calibrate the pen colors. The legend with the labels stays")
    parser.add_argument("--name", help="Name of the output files (default: input name and text range)")
    parser.add_argument("--spans", action="store_true", help="Print the \"spans\" of each text as pre-highlighted suggestions to correct on paper")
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
    docs = read_docs(args.input, settings.start, settings.max_docs, spans=args.spans)
    if not docs:
        raise SystemExit(f"No texts in {args.input} from index {settings.start}")
    labels = read_labels(args.labels) if args.labels else []
    suggestions = None
    if args.spans:
        check_spans(docs, labels, settings.start)
        # The pen's color is read from its box, or set when the scans are read
        suggestions = {"strike_swatch": settings.swatches}
    name = args.name or f"{args.input.stem}-{settings.start}-{settings.start + len(docs)}"
    args.output_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = args.output_dir / f"{name}.pdf"
    layout_path = args.output_dir / f"{name}.layout.json"
    layout = render(docs, labels, settings, pdf_path, suggestions)
    layout_path.write_text(json.dumps(layout, ensure_ascii=False), encoding="utf8")
    n_pages = len(layout["pages"])
    print(f"Wrote {len(docs)} texts on {n_pages} pages to {pdf_path}")
    if suggestions:
        n_spans = sum(len(doc["spans"]) for doc in docs)
        print(f"Printed {n_spans} spans as suggestions to correct")
    print(f"Wrote layout of batch {layout['batch']} to {layout_path}")


def read_docs(path: Path, start: int, max_docs: int, spans: bool = False) -> list[dict[str, Any]]:
    """The texts to print, with their spans if they're printed as
    suggestions. Without spans, the docs (and so the batch ID) are the same
    whether the input has spans or not."""
    docs = []
    with path.open(encoding="utf8") as f:
        for i, line in enumerate(f):
            if i < start or not line.strip():
                continue
            if len(docs) >= max_docs:
                break
            eg = flatten(json.loads(line))
            doc = {"text": eg["text"], "meta": eg.get("meta") or {}}
            if spans:
                doc["spans"] = [
                    {"start": s["start"], "end": s["end"], "label": s["label"]}
                    for s in sorted(eg.get("spans") or [], key=lambda s: (s["start"], s["end"]))
                ]
            docs.append(doc)
    return docs


def flatten(eg: dict[str, Any]) -> dict[str, Any]:
    """Prodigy's flat format ("text", "spans"), also from a row of
    `ellf datasets export`, which has the text in "input" and the spans in
    "user_anns", or "server_anns" if no one annotated it."""
    if "text" in eg or "input" not in eg:
        return eg
    anns = eg.get("user_anns") or {}
    spans = anns.get("spans") if "spans" in anns else (eg.get("server_anns") or {}).get("spans")
    return {"text": eg["input"]["text"], "spans": spans or [], "meta": eg.get("meta") or {}}


def check_spans(docs: list[dict[str, Any]], labels: list[str], start: int) -> None:
    """Spans to print need to be inside their text, not overlap, and use the
    labels of the label scheme."""
    for i, doc in enumerate(docs):
        where = f"Text {start + i + 1} (line {start + i + 1} of the input)"
        prev_end = 0
        for span in doc["spans"]:
            s, e = span["start"], span["end"]
            if not (0 <= s < e <= len(doc["text"])):
                raise SystemExit(f"{where}: span {s}-{e} is outside the text")
            if s < prev_end:
                raise SystemExit(f"{where}: spans overlap at {s}. Printed suggestions can't overlap")
            if labels and span["label"] not in labels:
                raise SystemExit(f"{where}: label {span['label']} isn't in the label scheme ({', '.join(labels)})")
            if not doc["text"][s:e].strip():
                raise SystemExit(f"{where}: span {s}-{e} is only whitespace")
            prev_end = e


def read_labels(value: str) -> list[str]:
    """The label names, from a label scheme JSON (an object with a key per
    label, or a list) or a comma-separated string. Any colors in the scheme
    are ignored: the pages don't name them."""
    path = Path(value)
    if not path.suffix == ".json" and not path.exists():
        labels = [name.strip() for name in value.split(",") if name.strip()]
    else:
        data = json.loads(path.read_text(encoding="utf8"))
        labels = [str(item) for item in data] if isinstance(data, (dict, list)) else []
    if not labels:
        raise SystemExit(f"No labels in {value}")
    if len(set(labels)) != len(labels):
        raise SystemExit(f"Labels in {value} aren't unique")
    if STRIKE_BOX in labels:
        raise SystemExit(f"'{STRIKE_BOX}' is the legend entry for the crossing-out pen: rename that label")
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


def render(
    docs: list[dict[str, Any]],
    labels: list[str],
    settings: Settings,
    pdf_path: Path,
    suggestions: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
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
    items = legend_items(labels, settings.swatches, suggestions)
    if items:
        # Same space as the legend gets in draw_header, with the widest page info
        _, rows = legend_rows(items, legend_width(page_w, margin, marker), settings.swatches)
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
    canvas.setTitle(f"Highlighter annotation batch {batch}" + (" (pre-highlighted)" if suggestions else ""))
    if suggestions:
        canvas.setSubject("Pre-highlighted entities: cross out wrong ones with a pen, highlight missing ones")
    for p in pages:
        draw_markers(canvas, p, margin, marker)
        draw_header(canvas, p, items, len(pages), margin, marker, settings.swatches, suggestions)
        draw_footer(canvas, p, docs, margin, marker, suggestions)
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
            if suggestions:
                draw_spans(canvas, block, docs[block.doc], page_h)
        canvas.showPage()
    canvas.save()

    layout = {
        "version": LAYOUT_VERSION,
        "batch": batch,
        "aruco_dict": ARUCO_DICT,
        "marker_ids": list(MARKER_IDS),
        "settings": asdict(settings),
        "labels": [{"label": name} for name in labels],
        "docs": docs,
        "pages": [asdict(p) for p in pages],
    }
    if suggestions:
        # The docs' "spans" were printed: the action reads the corrections
        layout["suggestions"] = suggestions
    return layout


def draw_spans(canvas: Canvas, block: Block, doc: dict[str, Any], page_h: float) -> None:
    """Draw the doc's spans on this block's lines: a gray bracket above the
    words, open where a span continues on the next line, with the label in
    the bracket at the start of the span, or above it if it doesn't fit."""
    text = doc["text"]
    for span in doc.get("spans") or []:
        for line in block.lines:
            a, b = max(span["start"], line.start), min(span["end"], line.end)
            if a >= b:
                continue
            # Whitespace at the edges of a line segment isn't printed
            while a < b and text[a].isspace():
                a += 1
            while b > a and text[b - 1].isspace():
                b -= 1
            if a >= b:
                continue
            x0, x1 = line.x[a - line.start], line.x[b - line.start]
            y = page_h - (line.top - BRACKET_GAP)  # PDF coordinates: from the bottom
            is_first, is_last = span["start"] >= line.start, span["end"] <= line.end
            canvas.setStrokeColor(GRAY)
            canvas.setLineWidth(0.6)
            canvas.setLineCap(0)
            label = span["label"] if is_first else ""
            label_w = pdfmetrics.stringWidth(label, "Helvetica", SPAN_LABEL_SIZE) if label else 0
            inline = label and label_w + 4.5 <= x1 - x0 - 1.5
            path = canvas.beginPath()
            if inline:
                # ┌ LABEL ───┐
                lx = x0 + 3.0
                path.moveTo(lx + label_w + 1.5, y)
                path.lineTo(x1, y)
                canvas.setFont("Helvetica", SPAN_LABEL_SIZE)
                canvas.setFillColor(GRAY)
                canvas.drawString(lx, y - SPAN_LABEL_SIZE * 0.35, label)
            else:
                path.moveTo(x0, y)
                path.lineTo(x1, y)
                if label:
                    # The label is wider than the span: above the bracket
                    canvas.setFont("Helvetica", SPAN_LABEL_SIZE)
                    canvas.setFillColor(GRAY)
                    canvas.drawString(x0, y + 1.2, label)
            canvas.drawPath(path, stroke=1, fill=0)
            # Ticks down at the span's boundaries, toward the words
            if is_first:
                canvas.line(x0, y + 0.3, x0, y - BRACKET_TICK)
                if inline:
                    canvas.line(x0, y, x0 + 1.5, y)
            if is_last:
                canvas.line(x1, y + 0.3, x1, y - BRACKET_TICK)
    canvas.setFillColorRGB(0, 0, 0)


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


def legend_items(labels: list[str], swatches: bool, suggestions: Optional[dict[str, Any]]) -> list[str]:
    """The legend's entries: the labels, and a box for the crossing-out pen
    if suggestions are printed and the boxes are on the page."""
    if suggestions and swatches:
        return labels + [STRIKE_BOX]
    return list(labels)


def draw_header(
    canvas: Canvas,
    page: Page,
    items: list[str],
    n_pages: int,
    margin: float,
    marker: float,
    swatches: bool = True,
    suggestions: Optional[dict[str, Any]] = None,
) -> None:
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
    if suggestions:
        canvas.setFont("Helvetica-Bold", 7)
        canvas.setFillColorRGB(0, 0, 0)
        canvas.drawRightString(info_right, h - margin - 10 * mm, "Pre-highlighted")
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(GRAY)
    if not items:
        return
    # Legend, with one calibration box per label: it has to end before the page info
    legend_right = left + legend_width(w, margin, marker)
    if swatches:
        canvas.drawString(left, h - margin - 3 * mm, "Mark each box once with the pen you use for it:")
    widths, rows = legend_rows(items, legend_right - left, swatches)
    for r, row in enumerate(rows):
        free = legend_right - left - sum(widths[i] + LABEL_GAP for i in row) - LEGEND_SPACING * (len(row) - 1)
        box_w = max(MIN_BOX_W, min(MAX_BOX_W, free / len(row))) if swatches else 0
        x = left
        y_top = margin + 5 * mm + r * LEGEND_ROW_HEIGHT
        for i in row:
            name = items[i]
            is_strike = suggestions is not None and name == STRIKE_BOX and i == len(items) - 1
            canvas.setFont("Helvetica" if is_strike else "Helvetica-Bold", 8)
            canvas.setFillColorRGB(0, 0, 0)
            canvas.drawString(x, h - y_top - BOX_H + 1.3 * mm, name)
            x += widths[i] + LABEL_GAP
            if swatches:
                canvas.setStrokeColor(LIGHT_GRAY)
                canvas.setLineWidth(0.5)
                canvas.rect(x, h - y_top - BOX_H, box_w, BOX_H, stroke=1, fill=0)
                box = [round(x, 2), round(y_top, 2), round(x + box_w, 2), round(y_top + BOX_H, 2)]
                if is_strike:
                    page.strike_swatch = box
                else:
                    page.swatches[name] = box
                x += box_w
            x += LEGEND_SPACING


def legend_width(page_w: float, margin: float, marker: float) -> float:
    """The width of the legend: from the top left marker to the page info
    left of the QR code, which is as wide as the widest page number and ID."""
    left = margin + marker + 5 * mm
    info_right = page_w - margin - marker - 5 * mm - marker - 4 * mm
    info_w = max(pdfmetrics.stringWidth(t, "Helvetica", 7) for t in ("Page 999/999", "ffffffff-999"))
    return info_right - info_w - 5 * mm - left


def legend_rows(items: list[str], available: float, swatches: bool) -> tuple[list[float], list[list[int]]]:
    """The width of each entry's text, and the entries on each row of the
    legend, so that their boxes are at least the minimum width."""
    widths = [pdfmetrics.stringWidth(name, "Helvetica-Bold", 8) for name in items]
    box = MIN_BOX_W if swatches else 0
    rows: list[list[int]] = [[]]
    for i in range(len(items)):
        row = rows[-1] + [i]
        needed = sum(widths[j] + LABEL_GAP + box for j in row) + LEGEND_SPACING * (len(row) - 1)
        if rows[-1] and needed > available:
            rows.append([i])
        else:
            rows[-1] = row
    return widths, rows


def draw_footer(
    canvas: Canvas,
    page: Page,
    docs: list[dict[str, Any]],
    margin: float,
    marker: float,
    suggestions: Optional[dict[str, Any]] = None,
) -> None:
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
    if suggestions:
        pen = "a pen in a color none of the highlighters have"
        if suggestions.get("strike_swatch"):
            pen += f" (mark the {STRIKE_BOX} box with it)"
        note = (
            f"Pre-highlighted: the gray brackets are suggestions. Leave the correct ones and cross out wrong ones "
            f"with {pen}: an X on the label is enough. Highlight missing names: a highlight over a suggestion "
            f"replaces it. Cross out a highlight to undo it, or a whole text to skip it."
        )
        canvas.setFont("Helvetica-Bold", 6)
        canvas.setFillColorRGB(0, 0, 0)
        note_lines = wrap_words(note, "Helvetica-Bold", 6, right - left)
        for note_line in note_lines:
            canvas.drawString(left, y, note_line)
            y -= 2.8 * mm
        canvas.setFont("Helvetica", 6)
        canvas.setFillColor(GRAY)
        lines = lines[: max(1, 4 - len(note_lines))]
    for line in lines[:4]:
        canvas.drawString(left, y, line)
        y -= 2.8 * mm


def wrap_words(text: str, font: str, size: float, width: float) -> list[str]:
    lines, current = [], ""
    for word in text.split():
        candidate = f"{current} {word}" if current else word
        if pdfmetrics.stringWidth(candidate, font, size) > width and current:
            lines.append(current)
            current = word
        else:
            current = candidate
    return lines + [current] if current else lines


if __name__ == "__main__":
    main()
