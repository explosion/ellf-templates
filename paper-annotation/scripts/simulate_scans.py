"""Simulate phone photos of highlighted pages, to test the processing
without printing anything. Highlights capitalized phrases with imperfect
strokes, photographs the page at an angle with uneven light and writes the
highlighted spans as gold data to compare the extraction with.

For pages printed with --spans, it corrects the printed suggestions like an
annotator would, with a ballpoint pen (--strike-color, marked in its box on
the page too) and the highlighters: it leaves most suggestions alone,
crosses some out (mostly with an X on the label, sometimes with a line
through the words), highlights over some to change their label or
boundaries, highlights missing names, makes a few mistakes and crosses
those highlights out with an X, and crosses out a whole text now and then,
which is then ignored. The gold data is the corrected spans, and
"answer": "ignore" for the texts crossed out.

    python scripts/simulate_scans.py output/batch.pdf output/batch.layout.json \
        output/sim-scans --labels assets/labels.json
"""

import argparse
import json
import random
import re
from pathlib import Path

import cv2
import numpy as np
import pymupdf

# Reflectance of real highlighter ink, a bit off the recipe's defaults so the
# calibration boxes matter (BGR, 0-1)
PEN_BGR = {
    "yellow": (0.30, 0.97, 1.0),
    "pink": (0.72, 0.45, 0.98),
    "blue": (0.98, 0.78, 0.42),
    "green": (0.42, 0.93, 0.55),
    "orange": (0.3, 0.68, 1.0),
    "purple": (0.98, 0.55, 0.72),
}
# Ballpoint ink of the crossing-out pens (BGR, 0-1)
STRIKE_BGR = {
    "red": (0.22, 0.16, 0.82),
    "blue": (0.75, 0.3, 0.15),
    "green": (0.3, 0.55, 0.1),
    "purple": (0.65, 0.2, 0.45),
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("pdf", type=Path)
    parser.add_argument("layout", type=Path)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--dpi", type=int, default=200, help="Resolution of the photo")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--no-swatches", action="store_true", help="Don't fill in the calibration boxes")
    parser.add_argument("--messy", type=float, default=1.0, help="How sloppy the strokes are (0 = perfect)")
    parser.add_argument("--strike-color", choices=sorted(STRIKE_BGR), default="red", help="Pen that crosses out suggestions")
    args = parser.parse_args()

    rng = random.Random(args.seed)
    layout = json.loads(args.layout.read_text(encoding="utf8"))
    scheme = json.loads(args.labels.read_text(encoding="utf8"))
    colors = {label: spec["meta"]["color"] for label, spec in scheme.items()}
    labels = list(colors)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    # Gold spans: capitalized phrases, with a random label each
    suggestions = layout.get("suggestions")
    gold = {}
    highlights = {}  # what's highlighted on paper, per doc
    strikes = {}  # pen marks per doc: ("label", span), ("line", span), ("x", span) or ("text", None)
    ignored = set()  # docs crossed out as a whole
    for i, doc in enumerate(layout["docs"]):
        names = []
        for m in re.finditer(r"(?<![\w&;>])[A-Z][\w.-]*(?: [A-Z][\w.-]*)*", doc["text"]):
            start, end = m.start(), m.end()
            if doc["text"][end - 1] == "." and not re.search(r"(Corp|Inc|Co|Ltd|[A-Z]\.[A-Z])\.$", m.group()):
                end -= 1
            names.append((start, end))
        if suggestions:
            gold[i], highlights[i], strikes[i] = correct(doc, names, labels, rng)
            if rng.random() < 0.08:
                ignored.add(i)
                gold[i] = []
                strikes[i].append(("text", None))
        else:
            gold[i] = [{"start": s, "end": e, "label": rng.choice(labels)} for s, e in names if rng.random() < 0.55]
            highlights[i], strikes[i] = gold[i], []

    pdf = pymupdf.open(str(args.pdf))
    s = args.dpi / 72
    for page_index, page in enumerate(layout["pages"]):
        pix = pdf[page_index].get_pixmap(dpi=args.dpi)
        img = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, pix.n)[:, :, :3][:, :, ::-1].astype(np.float32) / 255
        ink = np.ones_like(img)
        if not args.no_swatches:
            for label, (x0, y0, x1, y1) in page["swatches"].items():
                stroke(ink, x0 + 4, y0 + 3, x1 - 4, y1 - 2, PEN_BGR[colors[label]], s, rng, 0.5)
            if page.get("strike_swatch"):
                x0, y0, x1, y1 = page["strike_swatch"]
                strike(ink, x0 + 3, y0 + 2, x1 - 3, y1 - 2, STRIKE_BGR[args.strike_color], s, rng, 0.5)
        for block in page["blocks"]:
            for span in highlights[block["doc"]]:
                for line in block["lines"]:
                    a, b = max(span["start"], line["start"]), min(span["end"], line["end"])
                    if a >= b:
                        continue
                    x0 = line["x"][a - line["start"]]
                    x1 = line["x"][b - line["start"]]
                    stroke(ink, x0, line["top"], x1, line["bottom"], PEN_BGR[colors[span["label"]]], s, rng, args.messy)
            pen = STRIKE_BGR[args.strike_color]
            text = layout["docs"][block["doc"]]["text"]
            for kind, span in strikes[block["doc"]]:
                if kind == "text":
                    lines = block["lines"]
                    x0, x1 = min(ln["x"][0] for ln in lines), max(ln["x"][-1] for ln in lines)
                    x0, x1 = x0 + (x1 - x0) * rng.uniform(0.1, 0.4), x1 - (x1 - x0) * rng.uniform(0.1, 0.4)
                    cross(ink, x0, lines[0]["top"] - 6, x1, lines[-1]["bottom"] + 2, pen, s, rng, args.messy)
                    continue
                for line in block["lines"]:
                    a, b = max(span["start"], line["start"]), min(span["end"], line["end"])
                    while a < b and text[a].isspace():
                        a += 1
                    if a >= b:
                        continue
                    x0 = line["x"][a - line["start"]]
                    x1 = line["x"][b - line["start"]]
                    if kind == "line":
                        strike(ink, x0, line["top"], x1, line["bottom"], pen, s, rng, args.messy)
                    elif kind == "x":
                        cross(ink, x0 - 1, line["top"] - 2, min(x1, x0 + 40) + 1, line["bottom"] + 2, pen, s, rng, args.messy)
                    elif kind == "label" and a == span["start"]:
                        # An X on the label, at the start of the bracket above the words
                        lw = len(span["label"]) * 3.7
                        cx = x0 + 3 + lw / 2
                        cross(ink, cx - 5, line["top"] - 9, cx + 5, line["top"] + 1, pen, s, rng, args.messy)
                        break
        img = img * ink  # highlighter ink is transparent: multiply
        photo = photograph((img * 255).clip(0, 255).astype(np.uint8), rng)
        name = f"IMG_{1000 + page_index * 7}.jpg"  # like a phone, not the page ID
        cv2.imwrite(str(args.output_dir / name), photo, [cv2.IMWRITE_JPEG_QUALITY, 78])
    with (args.output_dir / "gold.jsonl").open("w", encoding="utf8") as f:
        for i, doc in enumerate(layout["docs"]):
            row = {"batch": layout["batch"], "text_number": i + 1, "text": doc["text"], "spans": gold[i]}
            if i in ignored:
                row["answer"] = "ignore"
            f.write(json.dumps(row) + "\n")
    print(f"Wrote {len(layout['pages'])} photos and gold.jsonl to {args.output_dir}")


def correct(doc, names, labels, rng):
    """Correct the printed spans of a doc like an annotator. Returns the gold
    spans, the highlights and the pen marks."""
    text = doc["text"]
    gold, highlights, marks = [], [], []
    for p in doc.get("spans") or []:
        r = rng.random()
        other = rng.choice([label for label in labels if label != p["label"]])
        words = [m.span() for m in re.finditer(r"\S+", text[p["start"] : p["end"]])]
        if r < 0.55:  # correct: leave it
            gold.append(p)
        elif r < 0.70:  # wrong: an X on its label
            marks.append(("label", p))
        elif r < 0.75:  # wrong: a line through the words
            marks.append(("line", p))
        elif r < 0.85:  # wrong label: an X on the label and a highlight in the right color
            marks.append(("label", p))
            span = {**p, "label": other}
            highlights.append(span)
            gold.append(span)
        elif r < 0.95 and len(words) > 1:  # too long: highlight the right part over it
            span = {"start": p["start"], "end": p["start"] + words[-2][1], "label": p["label"]}
            highlights.append(span)
            gold.append(span)
        else:  # wrong label: highlight over it without crossing it out
            span = {**p, "label": other}
            highlights.append(span)
            gold.append(span)
    printed = doc.get("spans") or []
    for start, end in names:
        if any(start < p["end"] and end > p["start"] for p in printed) or rng.random() > 0.3:
            continue
        span = {"start": start, "end": end, "label": rng.choice(labels)}
        highlights.append(span)
        if rng.random() < 0.15:  # a mistake: highlighted, then crossed out with an X
            marks.append(("x", span))
        else:
            gold.append(span)
    gold.sort(key=lambda s: s["start"])
    return gold, highlights, marks


def cross(ink, x0, top, x1, bottom, color, s, rng, messy):
    """An X with the pen over this box: two strokes corner to corner."""
    j = lambda: rng.uniform(-1.0, 1.0) * messy  # noqa: E731
    for (ax, ay), (bx, by) in (((x0, top), (x1, bottom)), ((x0, bottom), (x1, top))):
        mask = np.zeros(ink.shape[:2], np.float32)
        pts = np.array([[ax + j(), ay + j()], [bx + j(), by + j()]])
        cv2.polylines(mask, [np.int32(pts * s)], False, 1.0, thickness=max(1, int(round(rng.uniform(0.6, 1.0) * s))), lineType=cv2.LINE_AA)
        for c in range(3):
            ink[:, :, c] *= 1 - (1 - color[c]) * mask


def strike(ink, x0, top, x1, bottom, color, s, rng, messy):
    """A pen line through the words, a bit slanted and not quite straight."""
    h = bottom - top
    yc = (top + bottom) / 2 + rng.uniform(-0.15, 0.15) * h * messy
    slope = rng.uniform(-0.08, 0.08) * messy
    x0 -= rng.uniform(0, 3) * messy
    x1 += rng.uniform(0, 3) * messy
    n = max(2, int((x1 - x0) / 4))
    pts = [[x0 + (x1 - x0) * k / n, yc + slope * (x1 - x0) * (k / n - 0.5) + rng.uniform(-0.4, 0.4) * messy] for k in range(n + 1)]
    mask = np.zeros(ink.shape[:2], np.float32)
    cv2.polylines(mask, [np.int32(np.array(pts) * s)], False, 1.0, thickness=max(1, int(round(rng.uniform(0.6, 1.0) * s))), lineType=cv2.LINE_AA)
    for c in range(3):
        ink[:, :, c] *= 1 - (1 - color[c]) * mask


def stroke(ink, x0, top, x1, bottom, color, s, rng, messy):
    """A highlighter stroke: a bit wider or narrower than the words, wobbling
    and not quite even."""
    h = bottom - top
    x0 += rng.uniform(-3.5, 2.0) * messy
    x1 += rng.uniform(-2.0, 4.5) * messy
    y_off = rng.uniform(-0.15, 0.15) * h * messy
    thickness = h * rng.uniform(0.85, 1.15)
    yc = (top + bottom) / 2 + y_off
    tilt = rng.uniform(-0.012, 0.012) * messy
    mask = np.zeros(ink.shape[:2], np.float32)
    pts = np.array(
        [
            [x0, yc - thickness / 2],
            [x1, yc - thickness / 2 + tilt * (x1 - x0)],
            [x1, yc + thickness / 2 + tilt * (x1 - x0)],
            [x0, yc + thickness / 2],
        ]
    )
    cv2.fillPoly(mask, [np.int32(pts * s)], 1.0)
    strength = np.clip(rng.uniform(0.75, 1.0) + np.random.default_rng(rng.randrange(1 << 30)).normal(0, 0.06, mask.shape), 0.5, 1.0)
    for c in range(3):
        layer = 1 - (1 - color[c]) * mask * strength
        ink[:, :, c] *= layer


def photograph(img, rng):
    h, w = img.shape[:2]
    pad = int(0.08 * w)
    canvas = np.full((h + 2 * pad, w + 2 * pad, 3), (70, 80, 90), np.uint8)
    src = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    jitter = lambda: rng.uniform(-0.05, 0.05) * w  # noqa: E731
    dst = np.float32(
        [
            [pad + jitter(), pad + jitter()],
            [pad + w + jitter(), pad + jitter()],
            [pad + w + jitter(), pad + h + jitter()],
            [pad + jitter(), pad + h + jitter()],
        ]
    )
    M = cv2.getPerspectiveTransform(src, dst)
    photo = cv2.warpPerspective(img, M, (canvas.shape[1], canvas.shape[0]), dst=canvas, borderMode=cv2.BORDER_TRANSPARENT)
    # Uneven, warm light and a shadow across a corner
    yy, xx = np.mgrid[0 : photo.shape[0], 0 : photo.shape[1]].astype(np.float32)
    light = 0.78 + 0.22 * (xx / photo.shape[1]) * rng.uniform(0.6, 1.0)
    shadow = 1 - 0.25 * np.exp(-(((xx - photo.shape[1] * 0.2) ** 2 + (yy - photo.shape[0] * 0.85) ** 2) / (2 * (0.25 * photo.shape[1]) ** 2)))
    tint = np.array([0.92, 0.97, 1.0], np.float32)  # warm: less blue
    photo = photo.astype(np.float32) * (light * shadow)[..., None] * tint
    photo += np.random.default_rng(rng.randrange(1 << 30)).normal(0, 4, photo.shape)
    if rng.random() < 0.5:  # held upside down
        photo = photo[::-1, ::-1]
    return photo.clip(0, 255).astype(np.uint8)


if __name__ == "__main__":
    main()
