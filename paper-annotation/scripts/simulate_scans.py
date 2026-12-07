"""Simulate phone photos of highlighted pages, to test the processing
without printing anything. Highlights capitalized phrases with imperfect
strokes, photographs the page at an angle with uneven light and writes the
highlighted spans as gold data to compare the extraction with.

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
    args = parser.parse_args()

    rng = random.Random(args.seed)
    layout = json.loads(args.layout.read_text(encoding="utf8"))
    scheme = json.loads(args.labels.read_text(encoding="utf8"))
    colors = {label: spec["meta"]["color"] for label, spec in scheme.items()}
    labels = list(colors)
    args.output_dir.mkdir(parents=True, exist_ok=True)

    # Gold spans: capitalized phrases, with a random label each
    gold = {}
    for i, doc in enumerate(layout["docs"]):
        spans = []
        for m in re.finditer(r"(?<![\w&;>])[A-Z][\w.-]*(?: [A-Z][\w.-]*)*", doc["text"]):
            if rng.random() < 0.55:
                start, end = m.start(), m.end()
                if doc["text"][end - 1] == "." and not re.search(r"(Corp|Inc|Co|Ltd|[A-Z]\.[A-Z])\.$", m.group()):
                    end -= 1
                spans.append({"start": start, "end": end, "label": rng.choice(labels)})
        gold[i] = spans

    pdf = pymupdf.open(str(args.pdf))
    s = args.dpi / 72
    for page_index, page in enumerate(layout["pages"]):
        pix = pdf[page_index].get_pixmap(dpi=args.dpi)
        img = np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, pix.n)[:, :, :3][:, :, ::-1].astype(np.float32) / 255
        ink = np.ones_like(img)
        if not args.no_swatches:
            for label, (x0, y0, x1, y1) in page["swatches"].items():
                stroke(ink, x0 + 4, y0 + 3, x1 - 4, y1 - 2, PEN_BGR[colors[label]], s, rng, 0.5)
        for block in page["blocks"]:
            for span in gold[block["doc"]]:
                for line in block["lines"]:
                    a, b = max(span["start"], line["start"]), min(span["end"], line["end"])
                    if a >= b:
                        continue
                    x0 = line["x"][a - line["start"]]
                    x1 = line["x"][b - line["start"]]
                    stroke(ink, x0, line["top"], x1, line["bottom"], PEN_BGR[colors[span["label"]]], s, rng, args.messy)
        img = img * ink  # highlighter ink is transparent: multiply
        photo = photograph((img * 255).clip(0, 255).astype(np.uint8), rng)
        name = f"IMG_{1000 + page_index * 7}.jpg"  # like a phone, not the page ID
        cv2.imwrite(str(args.output_dir / name), photo, [cv2.IMWRITE_JPEG_QUALITY, 78])
    with (args.output_dir / "gold.jsonl").open("w", encoding="utf8") as f:
        for i, doc in enumerate(layout["docs"]):
            f.write(json.dumps({"batch": layout["batch"], "text_number": i + 1, "text": doc["text"], "spans": gold[i]}) + "\n")
    print(f"Wrote {len(layout['pages'])} photos and gold.jsonl to {args.output_dir}")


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
