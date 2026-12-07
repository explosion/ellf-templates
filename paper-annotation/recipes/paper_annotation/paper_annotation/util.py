"""Helpers shared by the recipes: labels with pen colors, the colors to show
them in, and reading assets that can be on cloud storage."""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Union

if TYPE_CHECKING:
    from ellf_pam_sdk.label_scheme import LabelScheme
    from ellf_recipes_sdk import Labels

# The annotator the annotations read from the scans are saved as
SCAN_ANNOTATOR = "paper-scan"

# Pen colors as lighter shades that work as backgrounds behind text in the
# annotation app. Colors that aren't here are used as they are.
UI_COLORS = {
    "yellow": "#ffe184",
    "orange": "#ffc98a",
    "pink": "#ffb3de",
    "red": "#ffa8a8",
    "purple": "#d9c2ff",
    "blue": "#a8d8ff",
    "green": "#b8f0a8",
}

COLORS_EXAMPLE = '{"PERSON": "yellow", "ORG": "pink"}'


def resolve_labels(label: Union["Labels", str]) -> tuple["LabelScheme", dict[str, str]]:
    """The label scheme and each label's pen color, from a labels asset with
    "meta": {"color": ...} per label, or a JSON object of labels and colors.

    RAISES (ValueError): If a label has no color, or two labels share one.
    """
    from ellf_pam_sdk.label_scheme import LabelScheme

    if isinstance(label, str):
        try:
            data = json.loads(label)
        except json.JSONDecodeError as exc:
            raise ValueError(f"The label colors need to be a JSON object like {COLORS_EXAMPLE}: {exc}") from None
        if not isinstance(data, dict) or not data or not all(isinstance(v, str) for v in data.values()):
            raise ValueError(f"The label colors need to be a JSON object like {COLORS_EXAMPLE}")
        scheme = LabelScheme.from_names(list(data))
        colors = {name: color.strip() for name, color in data.items()}
    else:
        scheme = label.load()
        colors = {}
        missing = []
        for spec in scheme.labels:
            color = (getattr(spec, "meta", None) or {}).get("color")
            if color:
                colors[spec.name] = str(color).strip()
            else:
                missing.append(spec.name)
        if missing:
            raise ValueError(
                f"Labels asset '{label.name}' has labels without a pen color: {', '.join(missing)}. "
                'Add "meta": {"color": "yellow"} to each label, with the color of the highlighter you use for it.'
            )
    seen: dict[str, str] = {}
    for name, color in colors.items():
        key = color.lower()
        if key in seen:
            raise ValueError(f"{seen[key]} and {name} both use {color}: each label needs a highlighter of its own color.")
        seen[key] = name
    return scheme, colors


def ui_color(color: str) -> str:
    return UI_COLORS.get(color.strip().lower(), color)


def color_theme(colors: dict[str, str]) -> dict[str, Any]:
    """Prodigy's custom_theme with the labels in the colors of their pens."""
    return {"labels": {name: ui_color(color) for name, color in colors.items()}}


def local_path(path: Any) -> Path:
    """A local copy of an asset's path, downloaded if it's on cloud storage."""
    from cloudpathlib import AnyPath, CloudPath

    p = AnyPath(str(path))
    if isinstance(p, CloudPath):
        tmp = Path(tempfile.mkdtemp(prefix="paper_annotation_"))
        target = tmp / p.name
        if p.is_dir():
            p.download_to(target)
        else:
            p.download_to(target)
        return target
    return Path(str(p))


def is_hex_color(color: str) -> bool:
    return bool(re.fullmatch(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?", color))
