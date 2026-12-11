from dataclasses import dataclass
from typing import Literal, Optional, Union

from ellf_recipes_sdk import (
    BoolProps,
    ChoiceProps,
    CustomTypeProps,
    Dataset,
    FloatProps,
    Input,
    Labels,
    Lang,
    OptionalProps,
    Props,
    TextProps,
    action_recipe,
    ellf_type,
    props,
)

from ..util import COLORS_EXAMPLE, SCAN_ANNOTATOR


@ellf_type(
    "paper-scans-read-advanced-settings",
    title="Advanced settings",
    description="How highlights and crossed-out suggestions are told apart from paper and print. The defaults work for normal highlighter pens on white paper.",
    props=CustomTypeProps(widget="collapsible"),
    field_props={
        "token_coverage": FloatProps(
            title="Highlighted share of a word",
            description="How much of a word has to be highlighted for it to count.",
            min=0.05,
            max=1.0,
            step=0.05,
        ),
        "gap_coverage": FloatProps(
            title="Highlighted share of a space",
            description="How much of the space between two words with the same color has to be highlighted for them to be one span.",
            min=0.0,
            max=1.0,
            step=0.05,
        ),
        "min_chroma": FloatProps(
            title="Minimum color strength",
            description="How colorful a pixel has to be to count as highlighted (Lab chroma). Lower it for faint pens.",
            min=1.0,
            max=60.0,
        ),
        "max_hue_diff": FloatProps(
            title="Maximum hue difference (degrees)",
            description="How far a highlight's hue can be from its pen's color.",
            min=5.0,
            max=90.0,
        ),
        "strike_color": TextProps(
            title="Crossing-out pen color",
            description="For pages printed with suggestions: the color of the pen that crossed them out (red, blue, green, purple or a hex color). Only used if its box on the pages wasn't marked.",
        ),
        "strike_coverage": FloatProps(
            title="Crossed-out share of a suggestion",
            description="For pages printed with suggestions: how much of a suggestion's width a pen line has to cross to remove it.",
            min=0.05,
            max=1.0,
            step=0.05,
        ),
    },
)
@dataclass
class ReadScansAdvancedSettings:
    token_coverage: float = 0.35
    gap_coverage: float = 0.2
    min_chroma: float = 12.0
    max_hue_diff: float = 40.0
    strike_coverage: float = 0.3
    strike_color: str = "red"


@action_recipe(
    title="Read highlighter scans",
    description="Turn scans or photos of pages you annotated with highlighter pens into named entity annotations. Each pen color is a label: the printed pages don't name colors, so you set them here, and the boxes filled in on the pages calibrate them. The pages are matched to the texts with the layout file of the printed PDF, so no OCR or model is needed. Pages printed with suggestions to correct keep the suggestions that weren't crossed out or highlighted over.",
    category="data",
    field_props={
        "dataset": props.dataset_choice,
        "scans": Props(
            title="Scans",
            description="Input asset with the scans or photos of the pages: JPEG, PNG or PDF files, in any order. Can include the .layout.json files of the printed PDFs.",
        ),
        "label": ChoiceProps(
            title="Labels and pen colors",
            description='Which highlighter color stands for which label: a labels asset with the color in each label\'s `meta`, like `{"color": "yellow"}`, or a JSON object of labels and colors. The printed pages only show the labels.',
            widget="switcher",
            choice={
                "labels": Props(
                    title="Asset",
                    description='Labels asset with the color of each label\'s highlighter in its `meta`, like `{"color": "yellow"}`.',
                ),
                "str": TextProps(
                    title="JSON",
                    description="JSON object of the labels and the colors of their highlighters.",
                    widget="json",
                    placeholder=COLORS_EXAMPLE,
                ),
            },
        ),
        "layout": OptionalProps(
            title="Layout files",
            optional_title="Use layout files from another asset",
            description="Input asset with the .layout.json files written next to the printed PDFs. By default, they're read from the scans asset.",
        ),
        "lang": props.lang,
        "paragraphs": BoolProps(
            title="One example per paragraph",
            description="Split texts with several paragraphs into one example per paragraph, so they're quicker to review.",
        ),
    },
    cli_names={
        "label-labels": "label-scheme",
        "label-str": "label-colors",
        **{f"advanced.{name}": name for name in ("token-coverage", "gap-coverage", "min-chroma", "max-hue-diff", "strike-coverage", "strike-color")},
    },
)
def paper_scans_read(
    *,
    dataset: Dataset[Literal["ner"]],
    scans: Input,
    label: Union[Labels, str],
    layout: Optional[Input] = None,
    lang: Lang = Lang["en"],  # type: ignore[valid-type]
    paragraphs: bool = False,
    advanced: ReadScansAdvancedSettings = ReadScansAdvancedSettings(),
) -> None:
    """Read the highlights in scans of printed pages and save them to a
    dataset as annotations of the paper-scan annotator, one example per text
    (or paragraph), with a crop of the scan for review. For pages printed
    with suggestions (`generate_pdfs.py --spans`), the spans are the printed
    ones as corrected on paper, the printed ones are kept under
    "printed_spans", and meta.corrections summarizes what changed.

    Contract:
        Raises:
            RecipeError: Before writing anything, if a label has no pen
                color, the layout files or scans are missing, or no page
                could be read.
    """
    import spacy
    from prodigy.errors import RecipeError
    from prodigy.structured_types import SpansManualExample
    from prodigy.util import msg, set_hashes

    from ellf_recipes_sdk import media, save_examples

    from .. import scan as scan_lib
    from ..util import local_path, resolve_labels

    try:
        _, colors = resolve_labels(label)
        scan_lib.strike_hue(advanced.strike_color)
    except ValueError as exc:
        raise RecipeError(str(exc)) from None
    msg.info("Pen colors: " + ", ".join(f"{name} = {color}" for name, color in colors.items()))

    scans_dir = local_path(scans.path)
    layout_dir = local_path(layout.path) if layout is not None else scans_dir
    layout_files = scan_lib.iter_layout_files(layout_dir)
    if not layout_files:
        raise RecipeError(
            f"No .layout.json files in '{(layout or scans).name}'",
            "Add the layout file that scripts/generate_pdfs.py wrote next to each printed PDF, to the scans asset or as its own asset.",
        )
    layouts = scan_lib.Layouts(scan_lib.Layout.from_path(p) for p in layout_files)
    msg.info(f"Read {len(layout_files)} layout file(s) with {len(layouts.pages)} pages")
    files = scan_lib.iter_scan_files(scans_dir)
    if not files:
        raise RecipeError(f"No images or PDFs in '{scans.name}'", "Upload JPEG, PNG or PDF scans of the pages.")
    msg.info(f"Reading {len(files)} scan file(s)")

    nlp = spacy.blank(lang.value)
    settings = scan_lib.Settings(
        token_coverage=advanced.token_coverage,
        gap_coverage=advanced.gap_coverage,
        min_chroma=advanced.min_chroma,
        max_hue_diff=advanced.max_hue_diff,
        strike_coverage=advanced.strike_coverage,
    )
    result = scan_lib.process_scans(
        scan_lib.iter_scan_images(files),
        layouts,
        colors,
        strike_color=advanced.strike_color,
        tokenizer=scan_lib.spacy_tokenizer(nlp),
        settings=settings,
        paragraphs=paragraphs,
        log=print,
    )
    if not result.pages:
        raise RecipeError(
            f"Couldn't read any of the {len(files)} scans",
            "Check that each photo shows the whole page with its four corner markers.",
        )

    examples = []
    corrections = {"kept": 0, "crossed_out": 0, "changed": 0, "added": 0, "removed": 0}
    for eg in result.examples:
        jpeg = eg.pop("_scan_jpeg", b"")
        eg.pop("_char_range", None)
        for key, spans in (eg.pop("_corrections", None) or {}).items():
            if eg.get("answer") != "ignore":
                corrections[key] += len(spans)
        if jpeg:
            eg["scan"] = media.put(jpeg, mimetype="image/jpeg")
        # A text crossed out on paper already has the answer "ignore"
        eg["answer"] = eg.get("answer", "accept")
        eg["_annotator_id"] = SCAN_ANNOTATOR
        eg["_view_id"] = "ner_manual"
        examples.append(set_hashes(eg, input_keys=("text",), task_keys=("spans",)))
    if examples:
        save_examples(
            dataset.name,
            examples,
            session_id=SCAN_ANNOTATOR,
            parse_as=SpansManualExample,
            view_id="ner_manual",
        )
    n_spans = sum(len(eg["spans"]) for eg in examples)
    counts = {name: sum(s["label"] == name for eg in examples for s in eg["spans"]) for name in colors}
    msg.good(
        f"Saved {len(examples)} examples with {n_spans} spans from {len(result.pages)} pages to '{dataset.name}'",
        ", ".join(f"{name}: {n}" for name, n in counts.items()),
    )
    ignored = [str(eg["meta"]["text_number"]) for eg in examples if eg.get("answer") == "ignore"]
    if ignored:
        msg.info(f"{len(ignored)} text(s) were crossed out on paper and saved with the answer 'ignore'", "Texts " + ", ".join(ignored))
    if any(eg.get("printed_spans") is not None for eg in examples):
        msg.info(
            "Printed suggestions: "
            + scan_lib.describe_corrections({k: [None] * n for k, n in corrections.items()})
            + " (changed: a highlight over the suggestion replaced it)"
        )
    if result.errors:
        msg.warn(f"Couldn't read {len(result.errors)} scan(s)", "\n".join(result.errors))
    if result.incomplete:
        msg.warn(
            f"Skipped {len(result.incomplete)} text(s) that continue on pages that weren't scanned",
            ", ".join(result.incomplete),
        )
    uncalibrated = [page for page, labels in result.calibrated.items() if not labels]
    if len(uncalibrated) == len(result.calibrated):
        msg.info("No calibration boxes were filled in, so the colors given for the labels were used as they are.")
