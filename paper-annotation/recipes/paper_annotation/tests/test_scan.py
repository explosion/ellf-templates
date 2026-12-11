import json

import pytest

from paper_annotation.scan import Settings, find_spans, label_colors, whitespace_tokenizer
from paper_annotation.util import color_theme, resolve_labels


def coverage(text, highlights):
    """Character coverage: {(start, end): (label, share)}, full share by default."""
    chars = {i: {} for i in range(len(text))}
    for (start, end), (label, share) in highlights.items():
        for i in range(start, end):
            chars[i] = {label: share}
    return chars


def spans_of(text, highlights, settings=Settings()):
    tokens = whitespace_tokenizer(text)
    return [(text[s["start"] : s["end"]], s["label"]) for s in find_spans(text, coverage(text, highlights), tokens, settings)]


def test_whole_words():
    text = "Steve Jobs met Google today."
    assert spans_of(text, {(0, 10): ("PERSON", 1.0), (15, 21): ("ORG", 1.0)}) == [("Steve Jobs", "PERSON"), ("Google", "ORG")]


def test_overshoot_into_next_word_is_trimmed():
    text = "Google of Mountain View"
    # The pen ran over the first letter of "of"
    assert spans_of(text, {(0, 8): ("ORG", 1.0)}) == [("Google", "ORG")]


def test_undershoot_keeps_the_word():
    text = "Lockheed Martin said"
    # The stroke stopped two letters before the end of "Martin"
    assert spans_of(text, {(0, 13): ("ORG", 1.0)}) == [("Lockheed Martin", "ORG")]


def test_punctuation_and_brackets_are_trimmed():
    text = "said (Reuters), and Missouri."
    assert spans_of(text, {(5, 15): ("ORG", 1.0), (20, 29): ("GPE", 1.0)}) == [("Reuters", "ORG"), ("Missouri", "GPE")]


def test_gap_between_strokes_splits_spans():
    text = "Intel AMD chips"
    assert spans_of(text, {(0, 5): ("ORG", 1.0), (6, 9): ("ORG", 1.0)}) == [("Intel", "ORG"), ("AMD", "ORG")]


def test_faint_highlight_below_threshold_is_ignored():
    text = "Intel chips"
    assert spans_of(text, {(0, 5): ("ORG", 0.2)}) == []


def test_label_colors_from_scheme():
    scheme = {"PERSON": {"meta": {"color": "yellow"}}, "ORG": {"meta": {"color": "pink"}}}
    assert label_colors(scheme) == {"PERSON": "yellow", "ORG": "pink"}
    with pytest.raises(ValueError, match="without a pen color"):
        label_colors({"PERSON": {}})
    with pytest.raises(ValueError, match="both use"):
        label_colors({"A": {"meta": {"color": "pink"}}, "B": {"meta": {"color": "Pink"}}})


def test_resolve_labels_from_json():
    scheme, colors = resolve_labels(json.dumps({"PERSON": "yellow", "GPE": "#00ff00"}))
    assert scheme.names() == ["PERSON", "GPE"]
    assert color_theme(colors) == {"labels": {"PERSON": "#ffe184", "GPE": "#00ff00"}}
    with pytest.raises(ValueError):
        resolve_labels("PERSON, ORG")


def test_corrections_of_printed_suggestions():
    from paper_annotation.scan import apply_corrections, describe_corrections

    text = "Steve Jobs met Google in Paris and Rome."
    tokens = whitespace_tokenizer(text)
    printed = [
        {"start": 0, "end": 10, "label": "PERSON"},  # left alone: kept
        {"start": 15, "end": 21, "label": "PRODUCT"},  # highlighted over as ORG: changed
        {"start": 25, "end": 30, "label": "ORG"},  # crossed out
        {"start": 35, "end": 39, "label": "GPE"},  # highlighted over in the same color: kept
    ]
    highlights = [{"start": 15, "end": 21, "label": "ORG"}, {"start": 35, "end": 39, "label": "GPE"}]
    struck = {i: 0.0 for i in range(len(text))}
    struck.update({i: 0.8 for i in range(25, 30)})
    spans, outcome = apply_corrections(text, printed, highlights, struck, tokens, Settings())
    assert [(text[s["start"] : s["end"]], s["label"]) for s in spans] == [
        ("Steve Jobs", "PERSON"),
        ("Google", "ORG"),
        ("Rome", "GPE"),
    ]
    assert spans[0]["token_start"] == 0 and spans[0]["token_end"] == 1
    assert describe_corrections(outcome) == "2 kept, 1 crossed out, 1 changed"


def test_highlight_over_crossed_out_suggestion_fixes_boundaries():
    from paper_annotation.scan import apply_corrections

    text = "Lockheed Martin Corp said"
    tokens = whitespace_tokenizer(text)
    printed = [{"start": 0, "end": 20, "label": "ORG"}]  # "Lockheed Martin Corp said"[:20]
    struck = {i: 0.9 for i in range(0, 20)}
    highlights = [{"start": 0, "end": 15, "label": "ORG", "token_start": 0, "token_end": 1}]
    spans, outcome = apply_corrections(text, printed, highlights, struck, tokens, Settings())
    assert [(text[s["start"] : s["end"]], s["label"]) for s in spans] == [("Lockheed Martin", "ORG")]
    assert len(outcome["changed"]) == 1 and not outcome["crossed_out"]


def test_strike_mask_finds_red_line_not_print_or_highlighter():
    import numpy as np

    from paper_annotation.scan import PenColors, strike_hue, strike_mask, to_lab

    img = np.ones((60, 200, 3), np.float32)  # BGR, white paper
    img[20:40, 10:60] = (0.0, 0.0, 0.0)  # black print
    img[10:50, 70:130] = (0.8, 0.55, 1.0)  # pink highlighter
    img[28:32, 140:195] = (0.2, 0.15, 0.8)  # red ballpoint line
    pens = PenColors.from_names({"PERSON": "yellow", "ORG": "pink"})
    mask = strike_mask(to_lab(img), pens, strike_hue("red"), Settings())
    assert mask[:, 142:193].any(axis=0).all()  # every column the line crosses
    assert not mask[:, :135].any()


def strike_box_scan(fill):
    """A page with an empty legend box for the crossing-out pen, filled in
    with fill(box) in BGR."""
    import numpy as np

    from paper_annotation.scan import Layout, PageScan

    scale = 3.0
    img = np.ones((int(40 * scale), int(80 * scale), 3), np.float32)
    page = {"page_id": "x-001", "blocks": [], "swatches": {}, "strike_swatch": [10, 10, 50, 22]}
    fill(img[int(10 * scale) : int(22 * scale), int(10 * scale) : int(50 * scale)])
    layout = Layout(batch="x", docs=[], pages={"x-001": page}, aruco_dict="DICT_4X4_50", suggestions={"strike_swatch": True})
    return PageScan("scan.jpg", "x-001", layout, page, img, scale, 4)


@pytest.mark.parametrize("pen,bgr", [("blue", (0.75, 0.3, 0.15)), ("green", (0.3, 0.55, 0.1)), ("red", (0.22, 0.16, 0.82))])
def test_strike_box_gives_pen_color(pen, bgr):
    from paper_annotation.scan import measure_strike_swatch, strike_name, to_lab

    def line(box):
        box[16:20, 8:-8] = bgr

    scan = strike_box_scan(line)
    hue = measure_strike_swatch(scan, to_lab(scan.image), Settings())
    assert hue is not None and strike_name(hue) == pen


def test_strike_box_ignores_empty_box_and_highlighter():
    from paper_annotation.scan import measure_strike_swatch, to_lab

    def highlighter(box):
        box[8:-8, 8:-8] = (0.98, 0.78, 0.42)  # light blue highlighter, not a pen

    for fill in (lambda box: None, highlighter):
        scan = strike_box_scan(fill)
        assert measure_strike_swatch(scan, to_lab(scan.image), Settings()) is None


def test_x_on_label_crosses_out_and_highlight_over_it_replaces_it():
    from paper_annotation.scan import apply_corrections, describe_corrections

    text = "Steve Jobs met Google in Paris and Rome."
    tokens = whitespace_tokenizer(text)
    printed = [
        {"start": 0, "end": 10, "label": "PERSON"},  # X on the label: crossed out
        {"start": 15, "end": 21, "label": "PRODUCT"},  # X on the label, highlighted as ORG: changed
        {"start": 25, "end": 30, "label": "GPE"},  # left alone: kept
    ]
    label_struck = {(0, 10, "PERSON"): 0.5, (15, 21, "PRODUCT"): 0.6, (25, 30, "GPE"): 0.0}
    highlights = [{"start": 15, "end": 21, "label": "ORG"}]
    struck = {i: 0.0 for i in range(len(text))}
    spans, outcome = apply_corrections(text, printed, highlights, struck, tokens, Settings(), label_struck)
    assert [(text[s["start"] : s["end"]], s["label"]) for s in spans] == [("Google", "ORG"), ("Paris", "GPE")]
    assert describe_corrections(outcome) == "1 kept, 1 crossed out, 1 changed"


def test_crossed_out_highlight_is_dropped():
    from paper_annotation.scan import apply_corrections, describe_corrections

    text = "The U.S. and European space agencies"
    tokens = whitespace_tokenizer(text)
    highlights = [{"start": 4, "end": 8, "label": "GPE"}, {"start": 13, "end": 21, "label": "GPE"}]
    struck = {i: 0.0 for i in range(len(text))}
    # Pen ink around "European": the ends of an X that stick out of the highlight
    pen_ink = {i: 0.0 for i in range(len(text))}
    pen_ink.update({12: 0.4, 13: 1.2, 20: 0.8})
    spans, outcome = apply_corrections(text, [], highlights, struck, tokens, Settings(), {}, pen_ink)
    assert [(text[s["start"] : s["end"]], s["label"]) for s in spans] == [("U.S.", "GPE")]
    assert describe_corrections(outcome) == "1 added, 1 highlights crossed out"


def block_lines(n, top=40.0, pitch=26.0, height=10.0, width=300.0):
    return [
        {"start": k * 50, "end": k * 50 + 50, "top": top + k * pitch, "bottom": top + k * pitch + height, "x": [width * j / 50 for j in range(51)]}
        for k in range(n)
    ]


def test_big_x_over_text_is_found_even_if_broken_up():
    import cv2
    import numpy as np

    from paper_annotation.scan import text_struck

    s = 2.0
    lines = block_lines(4)
    strikes = np.zeros((int(200 * s), int(320 * s)), np.uint8)
    top, bottom = lines[0]["top"] - 8, lines[-1]["bottom"]
    cv2.line(strikes, (int(80 * s), int(top * s)), (int(220 * s), int(bottom * s)), 1, 2)
    cv2.line(strikes, (int(80 * s), int(bottom * s)), (int(220 * s), int(top * s)), 1, 2)
    # Gaps where the print interrupts the stroke
    for line in lines:
        strikes[int((line["top"] + 3) * s) : int((line["top"] + 5) * s)] = 0
    assert text_struck(strikes.astype(bool), lines, s, Settings())


def test_label_xs_and_lines_through_words_dont_cross_out_the_text():
    import cv2
    import numpy as np

    from paper_annotation.scan import text_struck

    s = 2.0
    lines = block_lines(4)
    strikes = np.zeros((int(200 * s), int(320 * s)), np.uint8)
    for k, line in enumerate(lines):
        # An X on a label above each line
        x = 30 + 60 * k
        y0, y1 = line["top"] - 9, line["top"] + 1
        cv2.line(strikes, (int(x * s), int(y0 * s)), (int((x + 10) * s), int(y1 * s)), 1, 2)
        cv2.line(strikes, (int(x * s), int(y1 * s)), (int((x + 10) * s), int(y0 * s)), 1, 2)
        # A line through some words
        y = (line["top"] + line["bottom"]) / 2
        cv2.line(strikes, (int(150 * s), int(y * s)), (int(260 * s), int((y + 2) * s)), 1, 2)
    assert not text_struck(strikes.astype(bool), lines, s, Settings())


def test_crossed_out_text_is_ignored():
    from paper_annotation.scan import DocCoverage, make_example

    text = "Lockheed Martin will launch Atlas V."
    cov = DocCoverage(doc=0, chars={i: {} for i in range(len(text))}, crossed_out=True)
    printed = [{"start": 0, "end": 15, "label": "ORG"}]
    eg = make_example(text, 0, len(text), cov, whitespace_tokenizer, Settings(), printed)
    assert eg["answer"] == "ignore" and eg["spans"] == [] and eg["_crossed_out"]


def test_review_skips_crossed_out_texts():
    pytest.importorskip("prodigy")
    pytest.importorskip("ellf_recipes_sdk")
    from paper_annotation.recipes.review import review_stream

    rows = [
        {"text": "Kept text", "spans": [], "answer": "accept", "meta": {}},
        {"text": "Crossed out", "spans": [], "answer": "ignore", "meta": {"crossed_out": True}},
    ]
    assert [task["text"] for task in review_stream(rows)] == ["Kept text"]
