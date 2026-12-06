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
