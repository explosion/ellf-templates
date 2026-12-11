"""Read highlighter annotations from scans or photos of pages printed with
`scripts/generate_pdfs.py`.

The printed pages come with a layout file that has the position of every
printed character. So no OCR is needed: the scan is straightened with the four
ArUco markers in the page corners, the page is identified by its QR code, and
the color under each character is compared with the highlighter colors. Runs
of tokens with the same color become spans.

The printed pages don't name any colors. The label of each pen comes from the
colors given here, and the box of each label on the page, if it was filled
in, calibrates them to the pens that were really used.

Pages printed with `--spans` show suggestions to correct. Their layout file
has the printed spans, and the pages a box for the pen that crosses them out.
Its color is read from that box, or else it's the strike color given here. A
printed span stays unless it's crossed out (an X on its label, or a line
through its words) or a highlight overlaps it; the highlights are added as
usual, unless they're crossed out with the pen too. A text crossed out as a
whole (a stroke down most of its lines) gets the answer "ignore". The pen
can't be seen on top of a highlighter, so pen ink is only read around it.

This module has no Ellf or Prodigy dependencies, so it can be run on its own to
debug a scan:

    python -m paper_annotation.scan output/batch.layout.json scans/ \
        --labels assets/labels.json --debug debug/
"""

from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Optional, Sequence

import cv2
import numpy as np

logger = logging.getLogger(__name__)

QR_PREFIX = "ellf-hl:"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".bmp"}
PDF_SUFFIXES = {".pdf"}
LAYOUT_SUFFIX = ".layout.json"

# How highlighter ink looks on white paper, as reflectance (RGB, 0-1). Used for
# labels whose calibration box on the page wasn't filled in.
DEFAULT_COLORS: dict[str, tuple[float, float, float]] = {
    "yellow": (1.0, 0.95, 0.35),
    "orange": (1.0, 0.7, 0.35),
    "pink": (1.0, 0.55, 0.8),
    "red": (1.0, 0.45, 0.45),
    "purple": (0.75, 0.6, 1.0),
    "blue": (0.5, 0.8, 1.0),
    "green": (0.6, 0.95, 0.5),
}

# How the ink of a ballpoint or fineliner looks: darker and stronger than a
# highlighter. Used for the pen that crosses out printed suggestions.
STRIKE_INK_COLORS: dict[str, tuple[float, float, float]] = {
    "red": (0.8, 0.15, 0.2),
    "blue": (0.15, 0.3, 0.75),
    "green": (0.1, 0.55, 0.3),
    "purple": (0.45, 0.2, 0.65),
}


@dataclass
class Settings:
    """Thresholds for reading the highlights. The defaults work for normal
    highlighter pens on white paper."""

    # Pixels per pt of the straightened page (3 is ~216 dpi)
    scale: float = 3.0
    # Lightness (0-100) below which a pixel is printed text, not paper
    ink_lightness: float = 55.0
    # Chroma above which a paper pixel counts as highlighted
    min_chroma: float = 12.0
    # Max. difference in hue (degrees) to a pen's color
    max_hue_diff: float = 40.0
    # Share of a token's area that has to be highlighted
    token_coverage: float = 0.35
    # Share of the space between two tokens that has to be highlighted for
    # them to be one span
    gap_coverage: float = 0.2
    # Share of a calibration box that has to be filled in to use it
    swatch_coverage: float = 0.25
    # Crossing out printed suggestions. A pen pixel is darker than this
    # lightness (0-100); highlighter ink is lighter
    strike_lightness: float = 65.0
    # Max. difference in hue (degrees) to the crossing-out pen's color
    strike_hue_diff: float = 35.0
    # Share of a printed span's width that a line has to cross to remove it,
    # and of a highlight's width to cancel it. Measured in the middle of the
    # line (this share of its height from the top, to this share), so an X
    # on a label above the line that touches the tops of letters doesn't count
    strike_coverage: float = 0.3
    strike_band: tuple[float, float] = (0.35, 0.85)
    # A highlight is crossed out if there's this much pen ink (in pt²)
    # around it: from this many pt above its line to this many pt below, but
    # not on a printed label (that crosses out the suggestion). The pen
    # can't be seen on top of a highlighter, so this is mostly the arms of
    # an X that stick out
    highlight_strike_area: float = 0.5
    highlight_strike_band: tuple[float, float] = (9.0, 4.0)
    # Share of a printed label's width that pen ink has to cover (above the
    # line, where the label is) to cross out its suggestion
    label_strike_coverage: float = 0.12
    # A pen stroke through a whole text ignores it: a stroke this share of
    # the text's height, over at least two lines (or, for a text of one
    # line, this share of its width)
    text_strike_height: float = 0.6
    text_strike_width: float = 0.5


# Printed suggestions (scripts/generate_pdfs.py): the bracket is this far
# above the top of the line, and its label is in Helvetica of this size, at
# the start of the span, either in the bracket or above it
BRACKET_GAP, SPAN_LABEL_SIZE = 3.6, 5.5
# Average width of an uppercase letter of the label, as a share of its size
LABEL_CHAR_WIDTH = 0.68


# --- Layout -----------------------------------------------------------------


@dataclass
class Layout:
    """The layout of one batch of printed pages."""

    batch: str
    docs: list[dict[str, Any]]
    pages: dict[str, dict[str, Any]]  # by page ID
    aruco_dict: str
    settings: dict[str, Any] = field(default_factory=dict)
    source: str = ""
    # Printed with suggestions to correct: {"strike_swatch": true} if the
    # pages have a box for the crossing-out pen (older layouts have
    # {"strike_color": "red"}). The docs then have the printed "spans".
    suggestions: Optional[dict[str, Any]] = None

    @property
    def line_height(self) -> float:
        """Line height in pt."""
        return float(self.settings.get("font_size", 13)) * float(self.settings.get("line_height", 2.0))

    @classmethod
    def from_json(cls, data: dict[str, Any], source: str = "") -> "Layout":
        if "pages" not in data or "docs" not in data or "batch" not in data:
            raise ValueError(f"{source or 'Layout'} isn't a layout file from generate_pdfs.py")
        return cls(
            batch=data["batch"],
            docs=data["docs"],
            pages={page["page_id"]: page for page in data["pages"]},
            aruco_dict=data.get("aruco_dict", "DICT_4X4_50"),
            settings=data.get("settings") or {},
            source=source,
            suggestions=data.get("suggestions") or None,
        )

    @classmethod
    def from_path(cls, path: Path) -> "Layout":
        return cls.from_json(json.loads(Path(path).read_text(encoding="utf8")), source=str(path))


class Layouts:
    """All layouts of a run, to find the page a scan shows."""

    def __init__(self, layouts: Iterable[Layout]) -> None:
        self.layouts = list(layouts)
        self.pages: dict[str, tuple[Layout, dict[str, Any]]] = {}
        for layout in self.layouts:
            for page_id, page in layout.pages.items():
                self.pages[page_id] = (layout, page)
        if not self.pages:
            raise ValueError("The layout files have no pages")

    def get(self, page_id: str) -> Optional[tuple[Layout, dict[str, Any]]]:
        return self.pages.get(page_id)

    def geometries(self) -> list[dict[str, Any]]:
        """One page per distinct page geometry (size, markers, QR position),
        to try when straightening a scan whose page isn't known yet."""
        seen = {}
        for layout, page in self.pages.values():
            key = json.dumps([page["width"], page["height"], page["markers"], page.get("qr")])
            seen.setdefault(key, page)
        return list(seen.values())


# --- Loading scans ----------------------------------------------------------


def iter_scan_files(path: Path) -> list[Path]:
    path = Path(path)
    if path.is_file():
        return [path]
    files = [
        p
        for p in sorted(path.rglob("*"))
        if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES | PDF_SUFFIXES and not p.name.startswith(".")
    ]
    return files


def iter_layout_files(path: Path) -> list[Path]:
    path = Path(path)
    if path.is_file():
        return [path] if path.name.endswith(LAYOUT_SUFFIX) or path.suffix == ".json" else []
    return sorted(p for p in path.rglob(f"*{LAYOUT_SUFFIX}") if p.is_file())


def iter_scan_images(files: Iterable[Path], pdf_dpi: int = 250, max_side: int = 3500) -> Iterator[tuple[str, np.ndarray]]:
    """Yield (name, BGR image) for every image file and every page of a PDF
    scan. PDF pages are rendered at pdf_dpi, but at most max_side pixels on
    their long side: scanner apps often save pages at much larger sizes than
    the paper."""
    for path in files:
        if path.suffix.lower() in PDF_SUFFIXES:
            import pymupdf

            with pymupdf.open(str(path)) as doc:
                for i, page in enumerate(doc):
                    zoom = min(pdf_dpi / 72, max_side / max(page.rect.width, page.rect.height))
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
                    img = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, pix.n)
                    code = cv2.COLOR_RGBA2BGR if pix.n == 4 else cv2.COLOR_RGB2BGR
                    yield f"{path.name}#{i + 1}", cv2.cvtColor(img, code)
        else:
            img = cv2.imread(str(path), cv2.IMREAD_COLOR)
            if img is None:
                logger.warning("Can't read %s as an image, skipping it", path.name)
                continue
            yield path.name, img


# --- Straightening ----------------------------------------------------------


@dataclass
class PageScan:
    """A scan straightened onto its page's layout."""

    name: str
    page_id: str
    layout: Layout
    page: dict[str, Any]
    image: np.ndarray  # BGR, page coordinates * scale
    scale: float
    n_markers: int


class ScanError(Exception):
    """A scan that can't be read: no markers or no page ID found."""


def detect_markers(gray: np.ndarray, aruco_dict: str = "DICT_4X4_50") -> dict[str, np.ndarray]:
    dictionary = cv2.aruco.getPredefinedDictionary(getattr(cv2.aruco, aruco_dict))
    params = cv2.aruco.DetectorParameters()
    params.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    detector = cv2.aruco.ArucoDetector(dictionary, params)
    found: dict[str, np.ndarray] = {}
    # Large photos: markers are found faster and as reliably on a smaller copy
    factor = min(1.0, 2000 / max(gray.shape))
    small = cv2.resize(gray, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA) if factor < 1 else gray
    corners, ids, _ = detector.detectMarkers(small)
    if ids is None:
        return found
    for c, marker_id in zip(corners, ids.flatten()):
        pts = c[0] / factor
        if factor < 1:
            win = (5, 5)
            crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.01)
            pts = cv2.cornerSubPix(gray, pts.astype(np.float32).reshape(-1, 1, 2), win, (-1, -1), crit).reshape(-1, 2)
        found[str(int(marker_id))] = pts
    return found


def warp_to_page(img: np.ndarray, markers: dict[str, np.ndarray], page: dict[str, Any], scale: float) -> Optional[np.ndarray]:
    src, dst = [], []
    for marker_id, corners in markers.items():
        if marker_id in page["markers"]:
            src.extend(corners.tolist())
            dst.extend(page["markers"][marker_id])
    if len(src) < 8:  # at least two markers
        return None
    H, _ = cv2.findHomography(np.float32(dst) * scale, np.float32(src))
    if H is None:
        return None
    size = (int(round(page["width"] * scale)), int(round(page["height"] * scale)))
    return cv2.warpPerspective(img, H, size, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderValue=(255, 255, 255))


def read_page_id(page_img: np.ndarray, page: dict[str, Any], scale: float) -> Optional[str]:
    detector = cv2.QRCodeDetector()
    if page.get("qr"):
        x0, y0, x1, y1 = page["qr"]
        pad = (x1 - x0) * 0.4
        crop = page_img[
            max(0, int((y0 - pad) * scale)) : int((y1 + pad) * scale),
            max(0, int((x0 - pad) * scale)) : int((x1 + pad) * scale),
        ]
        for factor in (1.0, 2.0):
            img = cv2.resize(crop, None, fx=factor, fy=factor, interpolation=cv2.INTER_CUBIC) if factor != 1 else crop
            text, _, _ = detector.detectAndDecode(img)
            if text.startswith(QR_PREFIX):
                return text[len(QR_PREFIX) :]
    text, _, _ = detector.detectAndDecode(page_img)
    if text.startswith(QR_PREFIX):
        return text[len(QR_PREFIX) :]
    return None


def page_id_from_name(name: str, layouts: Layouts) -> Optional[str]:
    for match in re.findall(r"[0-9a-f]{8}-\d{3}", name):
        if layouts.get(match):
            return match
    return None


def straighten(name: str, img: np.ndarray, layouts: Layouts, scale: float = 3.0) -> PageScan:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    aruco_dicts = {layout.aruco_dict for layout in layouts.layouts}
    markers: dict[str, np.ndarray] = {}
    for aruco_dict in aruco_dicts:
        markers = detect_markers(gray, aruco_dict)
        if len(markers) >= 2:
            break
    if len(markers) < 2:
        raise ScanError(f"{name}: found {len(markers)} of the 4 corner markers, need at least 2. Is the whole page in the picture?")
    # Find the page: straighten with each page geometry and read the QR code
    for geometry in layouts.geometries():
        warped = warp_to_page(img, markers, geometry, scale)
        if warped is None:
            continue
        page_id = read_page_id(warped, geometry, scale) or page_id_from_name(name, layouts)
        if page_id is None:
            continue
        found = layouts.get(page_id)
        if found is None:
            raise ScanError(f"{name}: page {page_id} isn't in the layout files. Add the layout of its batch.")
        layout, page = found
        if page is not geometry:
            warped = warp_to_page(img, markers, page, scale)
        assert warped is not None
        return PageScan(name, page_id, layout, page, warped, scale, len(markers))
    raise ScanError(f"{name}: can't read the QR code with the page ID. Name the file after the page ID (e.g. 'f229112e-001.jpg') to use it anyway.")


# --- Colors ----------------------------------------------------------------


def reflectance(page_img: np.ndarray, scale: float, line_height_pt: float = 26.0) -> np.ndarray:
    """Divide out the paper color and lighting, so white paper is (1, 1, 1)
    everywhere, also in shadows. The paper color is the brightest value
    around each pixel, which skips text and highlights as long as there's
    some paper nearby."""
    img = page_img.astype(np.float32) / 255.0
    small_factor = 0.25
    small = cv2.resize(img, None, fx=small_factor, fy=small_factor, interpolation=cv2.INTER_AREA)
    k = max(3, int(line_height_pt * 1.5 * scale * small_factor) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))
    white = cv2.dilate(small, kernel)
    white = cv2.GaussianBlur(white, (0, 0), k / 2)
    white = cv2.resize(white, (img.shape[1], img.shape[0]), interpolation=cv2.INTER_LINEAR)
    return np.clip(img / np.maximum(white, 0.05), 0, 1)


def to_lab(bgr01: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(bgr01.astype(np.float32), cv2.COLOR_BGR2Lab)


def hue_of_rgb(rgb: Sequence[float]) -> tuple[float, float]:
    lab = to_lab(np.float32([[list(rgb)[::-1]]]))[0, 0]
    return math.degrees(math.atan2(lab[2], lab[1])) % 360, math.hypot(lab[1], lab[2])


@dataclass
class PenColors:
    """The hue of each label's pen."""

    hues: dict[str, float]  # label -> hue in degrees (Lab a*b* plane)
    calibrated: set[str] = field(default_factory=set)

    @classmethod
    def from_names(cls, colors: dict[str, str]) -> "PenColors":
        hues = {}
        for label, color in colors.items():
            key = color.strip().lower()
            if key in DEFAULT_COLORS:
                hues[label] = hue_of_rgb(DEFAULT_COLORS[key])[0]
            elif re.fullmatch(r"#?[0-9a-fA-F]{6}", key):
                h = key.lstrip("#")
                rgb = tuple(int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))
                hues[label] = hue_of_rgb(rgb)[0]
            else:
                known = ", ".join(DEFAULT_COLORS)
                raise ValueError(f"Unknown color '{color}' for {label}. Use one of {known} or a hex color like #ffe184.")
        return cls(hues)

    def with_calibration(self, measured: dict[str, float]) -> "PenColors":
        return PenColors({**self.hues, **measured}, calibrated=set(measured))


def strike_hue(color: str) -> float:
    """The hue of a crossing-out pen, by color name or hex code."""
    key = color.strip().lower()
    if key in STRIKE_INK_COLORS:
        return hue_of_rgb(STRIKE_INK_COLORS[key])[0]
    if re.fullmatch(r"#?[0-9a-fA-F]{6}", key):
        h = key.lstrip("#")
        return hue_of_rgb(tuple(int(h[i : i + 2], 16) / 255 for i in (0, 2, 4)))[0]
    raise ValueError(f"Unknown crossing-out pen color '{color}'. Use one of {', '.join(STRIKE_INK_COLORS)} or a hex color.")


def strike_name(hue: float) -> str:
    """The name of the crossing-out pen color closest to a hue."""
    return min(STRIKE_INK_COLORS, key=lambda name: abs((strike_hue(name) - hue + 180) % 360 - 180))


def _strike_label(color: Optional[str], hue: float) -> str:
    """A color name for the crossing-out pen, for messages and the review
    instructions: the one given, or the closest one to a hex code."""
    if color and color.strip().lower() in STRIKE_INK_COLORS:
        return color.strip().lower()
    return strike_name(hue)


def close_strike_hues(hue: float, pens: PenColors, min_diff: float = 30.0) -> list[str]:
    """Labels whose pen is close in hue to the crossing-out pen, so they're
    harder to tell apart."""
    return [label for label, h in pens.hues.items() if abs((h - hue + 180) % 360 - 180) < min_diff]


def strike_mask(lab: np.ndarray, pens: PenColors, hue_deg: float, settings: Settings) -> np.ndarray:
    """Pixels of the crossing-out pen: colorful, darker than a highlighter,
    and closer in hue to the pen than to any highlighter. The black print
    isn't colorful, and the edges of letters under a highlighter take the
    highlighter's hue, so neither counts."""
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    hue = np.degrees(np.arctan2(b, a)) % 360
    diff = np.abs((hue - hue_deg + 180) % 360 - 180)
    mask = (np.hypot(a, b) >= settings.min_chroma) & (L < settings.strike_lightness) & (diff <= settings.strike_hue_diff)
    for label_hue in pens.hues.values():
        mask &= diff < np.abs((hue - label_hue + 180) % 360 - 180)
    # Drop single specks of noise
    mask = cv2.morphologyEx(mask.astype(np.uint8), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    return mask.astype(bool)


def classify_pixels(lab: np.ndarray, pens: PenColors, settings: Settings) -> tuple[np.ndarray, list[str]]:
    """Label each pixel: -1 printed text, 0 paper, i + 1 the pen of labels[i].
    read_page marks the crossing-out pen as -2."""
    labels = list(pens.hues)
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    chroma = np.hypot(a, b)
    hue = np.degrees(np.arctan2(b, a)) % 360
    out = np.zeros(L.shape, np.int8)
    best_diff = np.full(L.shape, 360.0, np.float32)
    colored = chroma >= settings.min_chroma
    for i, label in enumerate(labels):
        diff = np.abs((hue - pens.hues[label] + 180) % 360 - 180)
        better = colored & (diff < best_diff) & (diff <= settings.max_hue_diff)
        out[better] = i + 1
        best_diff = np.where(better, diff, best_diff)
    out[(L < settings.ink_lightness) & ~colored] = -1
    return out, labels


def measure_swatches(scan: PageScan, lab: np.ndarray, pens: PenColors, settings: Settings) -> dict[str, float]:
    """The hue of each pen in its calibration box, if it was filled in."""
    measured = {}
    s = scan.scale
    for label, (x0, y0, x1, y1) in (scan.page.get("swatches") or {}).items():
        if label not in pens.hues:
            continue
        inset = 1.5
        box = lab[int((y0 + inset) * s) : int((y1 - inset) * s), int((x0 + inset) * s) : int((x1 - inset) * s)]
        if box.size == 0:
            continue
        chroma = np.hypot(box[..., 1], box[..., 2])
        colored = chroma >= settings.min_chroma * 1.5
        if colored.mean() < settings.swatch_coverage:
            continue
        a = float(np.median(box[..., 1][colored]))
        b = float(np.median(box[..., 2][colored]))
        measured[label] = math.degrees(math.atan2(b, a)) % 360
    return measured


def measure_strike_swatch(scan: PageScan, lab: np.ndarray, settings: Settings) -> Optional[float]:
    """The hue of the crossing-out pen in its box, if a line was drawn in it.
    A pen line covers much less of the box than a highlighter, but it's
    darker, so it's told apart from a highlighter swiped through by mistake."""
    if not scan.page.get("strike_swatch"):
        return None
    x0, y0, x1, y1 = scan.page["strike_swatch"]
    s, inset = scan.scale, 1.5
    box = lab[int((y0 + inset) * s) : int((y1 - inset) * s), int((x0 + inset) * s) : int((x1 - inset) * s)]
    if box.size == 0:
        return None
    chroma = np.hypot(box[..., 1], box[..., 2])
    ink = (chroma >= settings.min_chroma) & (box[..., 0] < settings.strike_lightness)
    if ink.sum() < 20 or ink.mean() < 0.02:
        return None
    a = float(np.median(box[..., 1][ink]))
    b = float(np.median(box[..., 2][ink]))
    return math.degrees(math.atan2(b, a)) % 360


# --- Reading the highlights -------------------------------------------------


@dataclass
class DocCoverage:
    """How much of each printed character is highlighted, per label."""

    doc: int
    # char offset -> {label: share of the character's paper area}
    chars: dict[int, dict[str, float]] = field(default_factory=dict)
    # (page_id, [x0, y0, x1, y1]) of each block of the doc, for crops
    regions: list[tuple[str, list[float]]] = field(default_factory=list)
    # char offset -> share of the character's width crossed by the
    # crossing-out pen (only for pages with printed suggestions)
    struck: dict[int, float] = field(default_factory=dict)
    # (start, end, label) of a printed span -> share of its label's width
    # crossed by the pen
    label_struck: dict[tuple[int, int, str], float] = field(default_factory=dict)
    # char offset -> pen ink (pt²) around the character, but not on a
    # printed label, for crossed-out highlights
    pen_ink: dict[int, float] = field(default_factory=dict)
    # Whether a pen stroke goes through the whole text: it's ignored
    crossed_out: bool = False


def read_page(
    scan: PageScan,
    pens: PenColors,
    settings: Settings,
    coverage: dict[tuple[str, int], DocCoverage],
    strike_hue_deg: Optional[float] = None,
) -> np.ndarray:
    """Add the highlights of a straightened page to the coverage per doc.
    strike_hue_deg is the hue of the crossing-out pen, for pages with printed
    suggestions. Returns the pixel labels, for debugging."""
    lab = to_lab(reflectance(scan.image, scan.scale, scan.layout.line_height))
    pixel_labels, labels = classify_pixels(lab, pens, settings)
    strikes: Optional[np.ndarray] = None
    if scan.layout.suggestions:
        if strike_hue_deg is None:
            strike_hue_deg = strike_hue(scan.layout.suggestions.get("strike_color") or "red")
        strikes = strike_mask(lab, pens, strike_hue_deg, settings)
        # A pen line is neither paper nor highlight
        pixel_labels[strikes] = -2
    s = scan.scale
    n = len(labels)
    # Integral images per class for fast sums over character boxes
    paper = (pixel_labels >= 0).astype(np.float32)
    integrals = [cv2.integral(paper)] + [cv2.integral((pixel_labels == i + 1).astype(np.float32)) for i in range(n)]

    def box_sum(integral: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> float:
        return float(integral[y1, x1] - integral[y0, x1] - integral[y1, x0] + integral[y0, x0])

    h, w = pixel_labels.shape

    def char_boxes(line: dict[str, Any]) -> Iterator[tuple[int, int, int]]:
        xs = line["x"]
        for k in range(line["end"] - line["start"]):
            cx0 = min(w - 1, max(0, int(round(xs[k] * s))))
            cx1 = min(w, max(cx0 + 1, int(round(xs[k + 1] * s))))
            yield line["start"] + k, cx0, cx1

    def rows(top: float, bottom: float) -> tuple[int, int]:
        y0 = min(h - 1, max(0, int(round(top * s))))
        return y0, min(h, max(y0 + 1, int(round(bottom * s))))

    # The highlights
    for block in scan.page["blocks"]:
        key = (scan.layout.batch, block["doc"])
        doc_cov = coverage.setdefault(key, DocCoverage(doc=block["doc"]))
        lines = block["lines"]
        if lines:
            x0 = min(line["x"][0] for line in lines)
            x1 = max(line["x"][-1] for line in lines)
            doc_cov.regions.append((scan.page_id, [x0, lines[0]["top"], x1, lines[-1]["bottom"]]))
        for line in lines:
            y0, y1 = rows(line["top"], line["bottom"])
            for i, cx0, cx1 in char_boxes(line):
                area = box_sum(integrals[0], cx0, y0, cx1, y1)
                if area <= 0:
                    doc_cov.chars[i] = {}
                    continue
                doc_cov.chars[i] = {label: box_sum(integrals[j + 1], cx0, y0, cx1, y1) / area for j, label in enumerate(labels)}
    if strikes is None:
        return pixel_labels

    # A stroke through a whole text, from all pen ink: a highlighter can
    # break up the stroke, but can't make one over several lines
    for block in scan.page["blocks"]:
        if block["lines"] and text_struck(strikes, block["lines"], s, settings):
            coverage[(scan.layout.batch, block["doc"])].crossed_out = True
    # Under a highlighter with a color close to the pen's, the edges of the
    # letters and of the stroke can look like pen ink: only use pen ink away
    # from the characters highlighted with it
    close = close_strike_hues(strike_hue_deg, pens, min_diff=settings.strike_hue_diff + 15)
    if close:
        strikes = strikes & ~highlighted_area(scan, coverage, s, settings, close)
    # Pen ink that isn't on a printed label: for crossed-out highlights
    off_labels = strikes.copy()
    for block in scan.page["blocks"]:
        doc = scan.layout.docs[block["doc"]]
        for span in doc.get("spans") or []:
            # An X on a label often reaches into the tops of the letters
            box = label_box(doc["text"], span, block["lines"], s, h, w, margin=1.5, below=0.5)
            if box is not None:
                bx0, by0, bx1, by1 = box
                off_labels[by0:by1, bx0:bx1] = False
    band0, band1 = settings.strike_band
    hb0, hb1 = settings.highlight_strike_band
    for block in scan.page["blocks"]:
        doc_cov = coverage[(scan.layout.batch, block["doc"])]
        lines = block["lines"]
        if not lines:
            continue
        doc = scan.layout.docs[block["doc"]]
        for span in doc.get("spans") or []:
            frac = label_strike(strikes, doc["text"], span, lines, s)
            if frac is not None:
                doc_cov.label_struck[(span["start"], span["end"], span["label"])] = frac
        for line in lines:
            lh = line["bottom"] - line["top"]
            sy0, sy1 = rows(line["top"] + band0 * lh, line["top"] + band1 * lh)
            py0, py1 = rows(line["top"] - hb0, line["bottom"] + hb1)
            for i, cx0, cx1 in char_boxes(line):
                # Columns with pen ink in the middle of the line: a line
                # through the words crosses most of them, at any slant
                doc_cov.struck[i] = float(strikes[sy0:sy1, cx0:cx1].any(axis=0).mean())
                doc_cov.pen_ink[i] = float(off_labels[py0:py1, cx0:cx1].sum()) / (s * s)
    return pixel_labels


def highlighted_area(
    scan: PageScan, coverage: dict[tuple[str, int], DocCoverage], s: float, settings: Settings, labels: list[str]
) -> np.ndarray:
    """The boxes of the characters highlighted for these labels, with a
    margin of 3 pt for the highlighter's stroke, and up to above the bracket
    of a printed suggestion (a gray line under a highlighter can look like
    pen ink)."""
    h, w = scan.image.shape[:2]
    area = np.zeros((h, w), dtype=bool)
    m = 3.0
    for block in scan.page["blocks"]:
        cov = coverage[(scan.layout.batch, block["doc"])]
        doc = scan.layout.docs[block["doc"]]
        under_bracket = {i for span in doc.get("spans") or [] for i in range(span["start"], span["end"])}
        for line in block["lines"]:
            y1 = min(h, int(np.ceil((line["bottom"] + m) * s)))
            for k in range(line["end"] - line["start"]):
                if max((cov.chars.get(line["start"] + k, {}).get(label, 0.0) for label in labels), default=0.0) < settings.token_coverage:
                    continue
                above = BRACKET_GAP + 3.0 if line["start"] + k in under_bracket else m
                y0 = max(0, int((line["top"] - above) * s))
                x0 = max(0, int((line["x"][k] - m) * s))
                x1 = min(w, int(np.ceil((line["x"][k + 1] + m) * s)))
                area[y0:y1, x0:x1] = True
    return area


def label_strike(strikes: np.ndarray, text: str, span: dict[str, Any], lines: list[dict[str, Any]], s: float) -> Optional[float]:
    """Share of the printed label of a suggestion that pen ink crosses, in
    the space above the line where the label and bracket are. None if the
    span doesn't start on these lines."""
    h, w = strikes.shape
    box = label_box(text, span, lines, s, h, w)
    if box is None:
        return None
    cx0, cy0, cx1, cy1 = box
    return float(strikes[cy0:cy1, cx0:cx1].any(axis=0).mean())


def label_box(
    text: str,
    span: dict[str, Any],
    lines: list[dict[str, Any]],
    s: float,
    h: int,
    w: int,
    margin: float = 0.0,
    below: float = 0.0,
) -> Optional[tuple[int, int, int, int]]:
    """The pixel box (x0, y0, x1, y1) of a printed suggestion's label and
    the start of its bracket, above the line (and this share of the line's
    height into it), or None if the span doesn't start on these lines."""
    start = span["start"]
    while start < span["end"] and text[start].isspace():
        start += 1
    line = next((ln for ln in lines if ln["start"] <= start < ln["end"]), None)
    if line is None:
        return None
    x0 = line["x"][start - line["start"]]
    label_w = len(span["label"]) * SPAN_LABEL_SIZE * LABEL_CHAR_WIDTH
    # The label is either in the bracket (from x0 + 3) or above it (from x0)
    rx0, rx1 = x0 - 1.0 - margin, x0 + 3.0 + label_w + 1.0 + margin
    ry0 = line["top"] - BRACKET_GAP - SPAN_LABEL_SIZE * 1.1 - margin
    ry1 = line["top"] + max(margin, below * (line["bottom"] - line["top"]))
    cx0, cx1 = max(0, int(round(rx0 * s))), min(w, int(round(rx1 * s)))
    cy0, cy1 = max(0, int(round(ry0 * s))), min(h, int(round(ry1 * s)))
    if cx1 <= cx0 or cy1 <= cy0:
        return None
    return cx0, cy0, cx1, cy1


def text_struck(strikes: np.ndarray, lines: list[dict[str, Any]], s: float, settings: Settings) -> bool:
    """Whether a pen stroke goes through the whole block of text: a stroke
    down most of its lines (a big X or a diagonal), or across most of a text
    of one line. Crossing out a label or a few words is much smaller."""
    h, w = strikes.shape
    x0 = min(line["x"][0] for line in lines)
    x1 = max(line["x"][-1] for line in lines)
    top = lines[0]["top"] - BRACKET_GAP - SPAN_LABEL_SIZE * 1.1
    bottom = lines[-1]["bottom"]
    cx0, cx1 = max(0, int(x0 * s)), min(w, int(np.ceil(x1 * s)))
    cy0, cy1 = max(0, int(top * s)), min(h, int(np.ceil(bottom * s)))
    if cx1 <= cx0 or cy1 <= cy0:
        return False
    region = strikes[cy0:cy1, cx0:cx1].astype(np.uint8)
    # Join the pieces of a stroke that the black print interrupts
    k = max(3, int(round(3.0 * s)))
    region = cv2.dilate(region, np.ones((k, k), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(region)
    if n <= 1:
        return False
    height = (bottom - top) * s
    if len(lines) == 1:
        return any(
            stats[i, cv2.CC_STAT_WIDTH] >= settings.text_strike_width * (x1 - x0) * s
            and stats[i, cv2.CC_STAT_WIDTH] >= 60 * s
            and stats[i, cv2.CC_STAT_HEIGHT] >= 0.6 * height
            for i in range(1, n)
        )
    # The print breaks a stroke into pieces: add up the rows that long
    # pieces cover. An X on a label or a word is much shorter than a line
    # pitch, and a line through words covers few rows.
    pitch = (lines[1]["top"] - lines[0]["top"]) * s
    rows = np.zeros(region.shape[0], dtype=bool)
    for i in range(1, n):
        bw, bh = stats[i, cv2.CC_STAT_WIDTH], stats[i, cv2.CC_STAT_HEIGHT]
        if math.hypot(bw, bh) >= 1.2 * pitch and bh >= 0.5 * pitch:
            y = stats[i, cv2.CC_STAT_TOP]
            rows[y : y + bh] = True
    covered = float(rows.sum())
    return covered >= settings.text_strike_height * height and covered >= 1.5 * pitch


@dataclass
class Token:
    text: str
    start: int
    end: int
    is_punct: bool = False


Tokenizer = Callable[[str], list[Token]]


def whitespace_tokenizer(text: str) -> list[Token]:
    """A fallback tokenizer that splits off punctuation, for running without
    spaCy."""
    return [
        Token(m.group(), m.start(), m.end(), not m.group()[0].isalnum())
        for m in re.finditer(r"\w+(?:[.'’]\w+)*|[^\w\s]", text)
    ]


def spacy_tokenizer(nlp: Any) -> Tokenizer:
    def tokenize(text: str) -> list[Token]:
        return [Token(t.text, t.idx, t.idx + len(t.text), t.is_punct) for t in nlp.make_doc(text)]

    return tokenize


def find_spans(text: str, chars: dict[int, dict[str, float]], tokens: list[Token], settings: Settings) -> list[dict[str, Any]]:
    """Turn the highlighted characters into token-based spans."""
    labeled: list[Optional[str]] = []
    for token in tokens:
        totals: dict[str, float] = {}
        n = 0
        for i in range(token.start, token.end):
            cov = chars.get(i)
            if cov is None or text[i].isspace():
                continue
            n += 1
            for label, value in cov.items():
                totals[label] = totals.get(label, 0.0) + value
        best = max(totals, key=lambda label: totals[label], default=None)
        if best is not None and n and totals[best] / n >= settings.token_coverage:
            labeled.append(best)
        else:
            labeled.append(None)

    def gap_covered(prev: Token, token: Token, label: str) -> bool:
        gap = range(prev.end, token.start)
        printed = [chars[i] for i in gap if i in chars]
        if not gap or len(printed) < len(gap):
            # No space between the tokens, or a line break
            return True
        return sum(c.get(label, 0.0) for c in printed) / len(printed) >= settings.gap_coverage

    groups: list[tuple[str, int, int]] = []  # label, first token, last token
    for i, label in enumerate(labeled):
        if label is None:
            continue
        if groups and groups[-1][0] == label and groups[-1][2] == i - 1 and gap_covered(tokens[i - 1], tokens[i], label):
            groups[-1] = (label, groups[-1][1], i)
        else:
            groups.append((label, i, i))

    def edge_covered(token: Token, label: str, at_start: bool) -> bool:
        """Whether the far end of an edge token is highlighted. A pen that
        runs over into the next word only covers the near end of it."""
        idx = [i for i in range(token.start, token.end) if i in chars]
        if len(idx) < 2:
            return True
        # Most of the word highlighted: the pen stopped a bit short
        if sum(chars[i].get(label, 0.0) for i in idx) / len(idx) >= 0.6:
            return True
        n = max(1, round(len(idx) * 0.4))
        far = idx[:n] if at_start else idx[-n:]
        return sum(chars[i].get(label, 0.0) for i in far) / n >= settings.token_coverage

    trimmed = []
    for label, first, last in groups:
        while first < last and not edge_covered(tokens[last], label, at_start=False):
            last -= 1
        while first < last and not edge_covered(tokens[first], label, at_start=True):
            first += 1
        if first == last and not (edge_covered(tokens[first], label, True) or edge_covered(tokens[first], label, False)):
            continue
        trimmed.append((label, first, last))

    spans = []
    for label, first, last in trimmed:
        # A possessive isn't part of a name: "Brazil" in "Brazil's"
        while first < last and tokens[last].text.lower() in ("'s", "’s", "'", "’"):
            last -= 1
        # Punctuation at the edges is usually the pen running over, unless
        # it's a bracket or quote that's closed or opened within the span
        bounds = None
        while bounds != (first, last):
            bounds = (first, last)
            # A pair around the whole span, like "(AP)", isn't part of it
            while first < last and _OPENERS.get(tokens[first].text, '"' if tokens[first].text == '"' else None) == tokens[last].text:
                first, last = first + 1, last - 1
            while first <= last and tokens[first].is_punct and not _pair_in_span(tokens, first, last, at_start=True):
                first += 1
            while first <= last and tokens[last].is_punct and not _pair_in_span(tokens, first, last, at_start=False):
                last -= 1
        if first > last:
            continue
        spans.append(
            {
                "start": tokens[first].start,
                "end": tokens[last].end,
                "token_start": first,
                "token_end": last,
                "label": label,
            }
        )
    return spans


_CLOSERS = {")": "(", "]": "[", "”": "“", "’": "‘"}
_OPENERS = {v: k for k, v in _CLOSERS.items()}


def _pair_in_span(tokens: list[Token], first: int, last: int, at_start: bool) -> bool:
    """Whether the bracket or quote at the span's start (or end) has its
    partner inside the span, as in "Atlas (V)"."""
    if at_start:
        text = tokens[first].text
        partner = _OPENERS.get(text, '"' if text == '"' else None)
        return partner is not None and any(t.text == partner for t in tokens[first + 1 : last + 1])
    text = tokens[last].text
    partner = _CLOSERS.get(text, '"' if text == '"' else None)
    return partner is not None and any(t.text == partner for t in tokens[first:last])


def split_paragraphs(text: str) -> list[tuple[int, int]]:
    out = []
    offset = 0
    for para in text.split("\n"):
        if para.strip():
            start = offset + len(para) - len(para.lstrip())
            out.append((start, offset + len(para.rstrip())))
        offset += len(para) + 1
    return out


# --- The whole run ----------------------------------------------------------


@dataclass
class ScanResult:
    """The examples read from a set of scans, and what went wrong."""

    examples: list[dict[str, Any]]
    pages: list[str]  # page IDs read
    errors: list[str]
    incomplete: list[str]  # docs with pages that weren't scanned
    calibrated: dict[str, list[str]]  # page ID -> labels calibrated on it
    # The crossing-out pen, for pages with printed suggestions: its color
    # name, and whether it was calibrated from its box on the pages
    strike_color: Optional[str] = None
    strike_calibrated: bool = False


def process_scans(
    images: Iterable[tuple[str, np.ndarray]],
    layouts: Layouts,
    colors: dict[str, str],
    *,
    strike_color: Optional[str] = None,
    tokenizer: Tokenizer = whitespace_tokenizer,
    settings: Settings = Settings(),
    paragraphs: bool = False,
    crops: bool = True,
    debug_dir: Optional[Path] = None,
    log: Callable[[str], None] = print,
) -> ScanResult:
    """Read the highlights from scans of printed pages and make one example
    per text (or paragraph) with its spans.

    colors (dict[str, str]): Label to the name or hex code of its pen's
        color. The boxes filled in on the pages calibrate them.
    strike_color (Optional[str]): Color of the pen that crossed out printed
        suggestions, if its box on the pages wasn't marked. Defaults to the
        color in older layout files, or red.
    RETURNS (ScanResult): Examples in Prodigy's format, with "text", "spans",
        "tokens" and "meta", and the crop of the scan as JPEG bytes under
        "_scan_jpeg" (if crops is True).
    """
    base_pens = PenColors.from_names(colors)
    if strike_color is not None:
        strike_hue(strike_color)  # raises if it's not a known color
    errors: list[str] = []
    scans: dict[str, PageScan] = {}
    calibrated: dict[str, list[str]] = {}
    measured_all: dict[str, list[float]] = {}
    measured_strike: list[float] = []
    for name, img in images:
        try:
            scan = straighten(name, img, layouts, settings.scale)
        except ScanError as exc:
            errors.append(str(exc))
            log(f"✘ {exc}")
            continue
        if scan.page_id in scans:
            log(f"⚠ {name}: page {scan.page_id} was already read from {scans[scan.page_id].name}, using the newer scan")
        scans[scan.page_id] = scan
        lab = to_lab(reflectance(scan.image, scan.scale, scan.layout.line_height))
        measured = measure_swatches(scan, lab, base_pens, settings)
        calibrated[scan.page_id] = sorted(measured)
        for label, hue in measured.items():
            measured_all.setdefault(label, []).append(hue)
        names = sorted(measured)
        if scan.layout.suggestions:
            hue = measure_strike_swatch(scan, lab, settings)
            if hue is not None:
                measured_strike.append(hue)
                names.append("crossing-out pen")
        log(f"✔ {name}: page {scan.page_id} ({scan.n_markers}/4 markers, calibrated: {', '.join(names) or 'none'})")
    # Pens that were calibrated on some page are used for all pages
    run_hues = {label: _circular_median(values) for label, values in measured_all.items()}
    run_pens = base_pens.with_calibration(run_hues)
    # The crossing-out pen: from its boxes, or the color given or in the layout
    strike_hue_deg: Optional[float] = None
    strike_label: Optional[str] = None
    if any(scan.layout.suggestions for scan in scans.values()):
        if measured_strike:
            strike_hue_deg = _circular_median(measured_strike)
            strike_label = strike_name(strike_hue_deg)
            log(f"ℹ Read the crossing-out pen from its box on {len(measured_strike)} page(s): {strike_label}")
        else:
            legacy = next((s.layout.suggestions.get("strike_color") for s in scans.values() if s.layout.suggestions), None)
            strike_hue_deg = strike_hue(strike_color or legacy or "red")
            strike_label = _strike_label(strike_color or legacy, strike_hue_deg)
            log(f"ℹ The crossing-out pen's box wasn't marked: reading what's crossed out with a {strike_label} pen")
        close = close_strike_hues(strike_hue_deg, run_pens)
        if close:
            log(f"⚠ The {strike_label} crossing-out pen is close in color to the pen of {', '.join(close)}: check the reading of crossed-out spans")
    coverage: dict[tuple[str, int], DocCoverage] = {}
    for page_id, scan in scans.items():
        page_pens = run_pens
        page_labels = read_page(scan, page_pens, settings, coverage, strike_hue_deg)
        if debug_dir is not None:
            write_debug(scan, page_labels, list(page_pens.hues), Path(debug_dir))

    examples: list[dict[str, Any]] = []
    incomplete: list[str] = []
    for layout in layouts.layouts:
        doc_pages: dict[int, set[str]] = {}
        for page_id, page in layout.pages.items():
            for block in page["blocks"]:
                doc_pages.setdefault(block["doc"], set()).add(page_id)
        for doc_index, page_ids in sorted(doc_pages.items()):
            scanned = page_ids & set(scans)
            if not scanned:
                continue
            doc = layout.docs[doc_index]
            if scanned != page_ids:
                incomplete.append(f"{layout.batch} text {doc_index + 1}")
                log(f"⚠ Text {doc_index + 1} of batch {layout.batch} is on pages {', '.join(sorted(page_ids))}, but only {', '.join(sorted(scanned))} were scanned: skipping it")
                continue
            cov = coverage[(layout.batch, doc_index)]
            text = doc["text"]
            printed = doc.get("spans") if layout.suggestions else None
            ranges = split_paragraphs(text) if paragraphs else [(0, len(text))]
            for para_index, (start, end) in enumerate(ranges):
                eg = make_example(text, start, end, cov, tokenizer, settings, printed)
                meta = dict(doc.get("meta") or {})
                meta.update(
                    {
                        "batch": layout.batch,
                        "text_number": doc_index + 1,
                        "pages": ", ".join(sorted(page_ids)),
                        "scans": ", ".join(sorted({scans[p].name for p in scanned})),
                    }
                )
                if len(ranges) > 1:
                    meta["paragraph"] = para_index + 1
                if printed is not None:
                    meta["corrections"] = describe_corrections(eg["_corrections"])
                    eg["strike_color"] = strike_label or "red"
                if eg.pop("_crossed_out", False):
                    meta["crossed_out"] = True
                    meta["corrections"] = "text crossed out: ignored"
                    log(f"ℹ Text {doc_index + 1} of batch {layout.batch} is crossed out: it's saved with the answer 'ignore'")
                eg["meta"] = meta
                if crops:
                    eg["_scan_jpeg"] = crop_scan(scans, cov, eg, text, start)
                examples.append(eg)
    return ScanResult(examples, sorted(scans), errors, incomplete, calibrated, strike_label, bool(measured_strike))


def make_example(
    text: str,
    start: int,
    end: int,
    cov: DocCoverage,
    tokenizer: Tokenizer,
    settings: Settings,
    printed: Optional[list[dict[str, Any]]] = None,
) -> dict[str, Any]:
    """The example for text[start:end]. With printed suggestions, the spans
    are the printed ones as corrected on paper, the printed spans are kept
    under "printed_spans", and what happened to them under "_corrections"."""
    sub = text[start:end]
    chars = {i - start: c for i, c in cov.chars.items() if start <= i < end}
    tokens = tokenizer(sub)
    spans = find_spans(sub, chars, tokens, settings)
    eg: dict[str, Any] = {
        "text": sub,
        "tokens": [
            {"text": t.text, "start": t.start, "end": t.end, "id": i, "ws": t.end < len(sub) and sub[t.end].isspace()}
            for i, t in enumerate(tokens)
        ],
        "spans": spans,
        "_char_range": [start, end],
    }
    if printed is not None:
        in_range = [
            {"start": p["start"] - start, "end": p["end"] - start, "label": p["label"]}
            for p in printed
            if p["start"] >= start and p["end"] <= end
        ]
        struck = {i - start: v for i, v in cov.struck.items() if start <= i < end}
        label_struck = {
            (a - start, b - start, label): v for (a, b, label), v in cov.label_struck.items() if a >= start and b <= end
        }
        pen_ink = {i - start: v for i, v in cov.pen_ink.items() if start <= i < end}
        eg["spans"], eg["_corrections"] = apply_corrections(sub, in_range, spans, struck, tokens, settings, label_struck, pen_ink)
        eg["printed_spans"] = [align_span(p, tokens) for p in in_range]
    if cov.crossed_out:
        # The whole text is crossed out: ignore it, whatever was marked in it
        eg["spans"] = []
        eg["answer"] = "ignore"
        eg["_crossed_out"] = True
    return eg


def align_span(span: dict[str, Any], tokens: list[Token]) -> dict[str, Any]:
    """A span with its token indices, widened to whole tokens."""
    inside = [i for i, t in enumerate(tokens) if t.end > span["start"] and t.start < span["end"]]
    if not inside:
        return {"start": span["start"], "end": span["end"], "label": span["label"]}
    first, last = inside[0], inside[-1]
    return {"start": tokens[first].start, "end": tokens[last].end, "token_start": first, "token_end": last, "label": span["label"]}


def apply_corrections(
    text: str,
    printed: list[dict[str, Any]],
    highlights: list[dict[str, Any]],
    struck: dict[int, float],
    tokens: list[Token],
    settings: Settings,
    label_struck: Optional[dict[tuple[int, int, str], float]] = None,
    pen_ink: Optional[dict[int, float]] = None,
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Merge the printed suggestions with the corrections on paper:
    - a highlight crossed out with the pen (an X or a line over its words)
      is a mistake: it's dropped,
    - a highlight over a printed span replaces it, so annotators can change
      a label or the boundaries by highlighting, with the label crossed out
      or not,
    - a printed span crossed out with the pen, on its label or through its
      words, is removed,
    - other printed spans stay,
    - highlights elsewhere are added.
    RETURNS: The spans, and the printed spans by outcome ("kept",
        "crossed_out", "changed"), with the highlights "added" and the
        highlights crossed out ("removed").
    """
    label_struck = label_struck or {}

    def through_words(span: dict[str, Any]) -> bool:
        widths = [struck[i] for i in range(span["start"], span["end"]) if i in struck and not text[i].isspace()]
        return bool(widths) and sum(widths) / len(widths) >= settings.strike_coverage

    out: dict[str, list[dict[str, Any]]] = {"kept": [], "crossed_out": [], "changed": [], "added": [], "removed": []}
    pen_ink = pen_ink or {}

    def highlight_crossed(span: dict[str, Any]) -> bool:
        # The arms of an X stick out a little on either side
        ink = sum(pen_ink.get(i, 0.0) for i in range(span["start"] - 1, span["end"] + 1))
        return ink >= settings.highlight_strike_area

    removed = [h for h in highlights if highlight_crossed(h)]
    highlights = [h for h in highlights if h not in removed]
    out["removed"] = removed
    spans = list(highlights)
    for p in printed:
        over = [h for h in highlights if h["start"] < p["end"] and h["end"] > p["start"]]
        if over:
            same = len(over) == 1 and (over[0]["start"], over[0]["end"], over[0]["label"]) == (p["start"], p["end"], p["label"])
            out["kept" if same else "changed"].append(p)
            continue
        on_label = label_struck.get((p["start"], p["end"], p["label"]), 0.0) >= settings.label_strike_coverage
        if on_label or through_words(p):
            out["crossed_out"].append(p)
            continue
        out["kept"].append(p)
        spans.append(align_span(p, tokens))
    out["added"] = [h for h in highlights if not any(h["start"] < p["end"] and h["end"] > p["start"] for p in printed)]
    spans.sort(key=lambda s: (s["start"], s["end"]))
    return spans, out


def describe_corrections(corrections: dict[str, list[dict[str, Any]]]) -> str:
    """A summary like "3 kept, 1 crossed out, 1 changed, 2 added"."""
    labels = {"removed": "highlights crossed out"}
    keys = ("kept", "crossed_out", "changed", "added", "removed")
    parts = [f"{len(corrections[k])} {labels.get(k, k.replace('_', ' '))}" for k in keys if corrections.get(k)]
    return ", ".join(parts) or "no suggestions"


def crop_scan(scans: dict[str, PageScan], cov: DocCoverage, eg: dict[str, Any], text: str, offset: int, max_width: int = 1100) -> bytes:
    """A JPEG of the part of the straightened scan that shows the text."""
    start, end = eg["_char_range"]
    parts = []
    for page_id, _ in cov.regions:
        scan = scans[page_id]
        lines = [
            line
            for block in scan.page["blocks"]
            if block["doc"] == cov.doc
            for line in block["lines"]
            if line["end"] > start and line["start"] < end
        ]
        if not lines:
            continue
        s = scan.scale
        pad = 6
        x0 = min(line["x"][0] for line in lines) - pad - 14
        x1 = max(line["x"][-1] for line in lines) + pad
        y0 = lines[0]["top"] - pad - 4
        y1 = lines[-1]["bottom"] + pad + 4
        h, w = scan.image.shape[:2]
        crop = scan.image[max(0, int(y0 * s)) : min(h, int(y1 * s)), max(0, int(x0 * s)) : min(w, int(x1 * s))]
        parts.append(crop)
    if not parts:
        return b""
    width = max(p.shape[1] for p in parts)
    parts = [cv2.copyMakeBorder(p, 0, 0, 0, width - p.shape[1], cv2.BORDER_CONSTANT, value=(255, 255, 255)) for p in parts]
    img = np.vstack(parts)
    if img.shape[1] > max_width:
        f = max_width / img.shape[1]
        img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 82])
    return buf.tobytes() if ok else b""


def write_debug(scan: PageScan, pixel_labels: np.ndarray, labels: list[str], debug_dir: Path) -> None:
    """Write the straightened page with the pixels that count as each pen,
    and the crossing-out pen in black."""
    debug_dir.mkdir(parents=True, exist_ok=True)
    palette = np.array([[0, 0, 0], [0, 200, 255], [180, 60, 255], [255, 140, 0], [0, 180, 0], [0, 0, 255], [255, 0, 255]], np.uint8)
    overlay = scan.image.copy()
    for i in range(len(labels)):
        overlay[pixel_labels == i + 1] = palette[(i + 1) % len(palette)]
    overlay[pixel_labels == -2] = (0, 0, 0)
    out = cv2.addWeighted(scan.image, 0.5, overlay, 0.5, 0)
    cv2.imwrite(str(debug_dir / f"{scan.page_id}.jpg"), out, [cv2.IMWRITE_JPEG_QUALITY, 85])


def _circular_median(degrees: list[float]) -> float:
    x = float(np.median([math.cos(math.radians(d)) for d in degrees]))
    y = float(np.median([math.sin(math.radians(d)) for d in degrees]))
    return math.degrees(math.atan2(y, x)) % 360


def label_colors(scheme_json: dict[str, Any]) -> dict[str, str]:
    """Label to pen color from a label scheme's "meta": {"color": ...}."""
    colors = {}
    missing = []
    for label, spec in scheme_json.items():
        color = ((spec or {}).get("meta") or {}).get("color")
        if color:
            colors[label] = str(color)
        else:
            missing.append(label)
    if missing:
        raise ValueError(f'Labels without a pen color: {", ".join(missing)}. Add "meta": {{"color": "yellow"}} to each label.')
    seen: dict[str, str] = {}
    for label, color in colors.items():
        key = color.strip().lower()
        if key in seen:
            raise ValueError(f"{seen[key]} and {label} both use {color}: each label needs its own pen color.")
        seen[key] = label
    return colors


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Read highlights from scans of printed pages.")
    parser.add_argument("layouts", type=Path, help="Layout file or directory with .layout.json files")
    parser.add_argument("scans", type=Path, help="Scan image, PDF or directory of them")
    parser.add_argument("--labels", type=Path, required=True, help="Label scheme JSON with each label's pen color in its \"meta\"")
    parser.add_argument("--strike-color", help="Color of the pen that crossed out suggestions, if its box wasn't marked (default: red)")
    parser.add_argument("--output", type=Path, help="JSONL file for the examples")
    parser.add_argument("--debug", type=Path, help="Directory for debug images of each page")
    parser.add_argument("--paragraphs", action="store_true", help="One example per paragraph")
    parser.add_argument("--spacy", action="store_true", help="Tokenize with spaCy's English tokenizer")
    args = parser.parse_args()
    layouts = Layouts(Layout.from_path(p) for p in iter_layout_files(args.layouts))
    colors = label_colors(json.loads(args.labels.read_text(encoding="utf8")))
    tokenizer = whitespace_tokenizer
    if args.spacy:
        import spacy

        tokenizer = spacy_tokenizer(spacy.blank("en"))
    result = process_scans(
        iter_scan_images(iter_scan_files(args.scans)),
        layouts,
        colors,
        strike_color=args.strike_color,
        tokenizer=tokenizer,
        paragraphs=args.paragraphs,
        crops=False,
        debug_dir=args.debug,
    )
    for eg in result.examples:
        spans = ", ".join(f"{eg['text'][s['start']:s['end']]} ({s['label']})" for s in eg["spans"])
        ignored = " [ignore: text crossed out]" if eg.get("answer") == "ignore" else ""
        print(f"[{eg['meta']['text_number']}]{ignored} {spans or '-'}")
        if "_corrections" in eg:
            details = [
                f"{name}: " + ", ".join(eg["text"][p["start"] : p["end"]] for p in eg["_corrections"][key])
                for key, name in (("crossed_out", "crossed out"), ("removed", "highlights crossed out"))
                if eg["_corrections"].get(key)
            ]
            print(f"    {eg['meta']['corrections']}" + (f" ({'; '.join(details)})" if details else ""))
    if args.output:
        with args.output.open("w", encoding="utf8") as f:
            for eg in result.examples:
                eg.pop("_scan_jpeg", None)
                eg.pop("_corrections", None)
                f.write(json.dumps(eg, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
