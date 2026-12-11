from typing import Any, Dict, Iterable, Iterator, List, Literal, Union

from ellf_recipes_sdk import (
    AnnotationSettings,
    BoolProps,
    ChoiceProps,
    Dataset,
    InputDataset,
    Labels,
    Props,
    RecipeSettingsType,
    TextProps,
    props,
    task_recipe,
)

from ..util import COLORS_EXAMPLE, SCAN_ANNOTATOR

# On one line: Prodigy keeps line breaks in HTML blocks (white-space: pre-wrap)
SCAN_TEMPLATE_HIDDEN = (
    '{{#scan}}<details class="paper-scan"><summary>Show the scan</summary>'
    '<img src="{{scan}}" alt="The highlighted text in the scan" style="max-width: 100%; height: auto" /></details>{{/scan}}'
)
SCAN_TEMPLATE_SHOWN = (
    '{{#scan}}<div class="paper-scan paper-scan-shown">'
    '<img src="{{scan}}" alt="The highlighted text in the scan" style="max-width: 100%; height: auto" /></div>{{/scan}}'
)

GLOBAL_CSS = """
.prodigy-content:has(> .paper-scan) { padding-top: 0; padding-bottom: 12px; white-space: normal; }
.prodigy-content:has(> .paper-scan-shown) { margin-top: 12px; padding-top: 24px; padding-bottom: 20px; border-top: 1px solid rgba(0, 0, 0, 0.1); }
.paper-scan { text-align: left; }
.paper-scan summary { cursor: pointer; font-size: 14px; opacity: 0.75; padding: 4px 0; }
.paper-scan img { display: block; max-width: 100%; border-radius: 4px; box-shadow: 0 1px 4px rgba(0, 0, 0, 0.2); }
.paper-scan summary + img { margin-top: 6px; }
"""

INSTRUCTIONS = """\
# Check the highlights from paper

These texts were printed and annotated on paper with highlighter pens, one
color per label. The highlights were read from scans of the pages and are
already marked. Check that each one has the right label and covers the whole
name and nothing else, then correct it if needed.

{label_table}

## What to look out for

- **Pen running over:** a stroke that ran into the next word or punctuation
  adds it to the span. Remove what isn't part of the name.
- **Pen stopping short:** a stroke that ended early leaves the last letters
  out, so the word may be missing. Add it back.
- **Names next to each other:** two names with the same color and no gap
  between the strokes become one span. Split them.
- **Faint or missed highlights:** a light stroke may not have been read. If
  the scan shows a highlight that isn't marked, add it.
- **Changes of mind:** something crossed out or highlighted by mistake on
  paper is read like any highlight. Remove it.

Compare with the scan under the text (click **Show the scan** if it's folded away). If a text
can't be checked, for example because the scan is unreadable, skip it.
"""

CORRECTIONS_INSTRUCTIONS = """
## Pre-highlighted texts

Some texts were printed with suggestions to correct, such as a model's
predictions, shown on paper as gray brackets above the words with the label
at the start. On paper, correct suggestions were left alone, wrong ones
crossed out with a {strike} pen (an X on the label or a line through the
words), and missing names highlighted. A highlight over a suggestion
replaces it, for example to change its label or boundaries. A highlight
crossed out with the pen was a mistake and is dropped, and texts crossed
out as a whole are skipped. The spans here are the result, and
**corrections** in the meta says how many suggestions were kept, crossed
out or changed, and how many highlights were crossed out.

- **Missed crossing-out:** a small or faint X may not have been read, so a
  wrong suggestion or highlight is still marked. Remove it if it's crossed
  out in the scan. An X over a highlight in a color close to the pen's is
  the hardest to see.
- **Crossed out by mistake:** an X on a neighboring label or highlight, or
  a line that ran on, can remove a correct span. Add it back if the scan
  shows it wasn't crossed out.
- **Kept but wrong:** the annotator may have missed a wrong suggestion. Only
  correct it if the task asks you to correct the annotator.
"""


def label_table(colors: Dict[str, str], definitions: Dict[str, Dict[str, Any]]) -> str:
    from ..util import ui_color

    rows = ["| Label | Highlighter | Description |", "| --- | --- | --- |"]
    for name, color in colors.items():
        swatch = f'<span style="background: {ui_color(color)}; padding: 0 0.6em; border-radius: 3px">{color}</span>'
        description = (definitions.get(name) or {}).get("description", "").replace("|", "\\|").replace("\n", " ")
        rows.append(f"| **{name}** | {swatch} | {description} |")
    return "\n".join(rows)


def load_rows(input: InputDataset) -> List[Dict[str, Any]]:
    from prodigy.structured_types import SpansManualExample

    return [SpansManualExample.from_dict(d).to_unst() for d in input.load()]


def review_stream(rows: Iterable[Dict[str, Any]]) -> Iterator[Dict[str, Any]]:
    """The scan's annotations as tasks with the spans as suggestions."""
    from prodigy.util import set_hashes

    rows = list(rows)
    # Prefer the scan's own annotations if the dataset has others as well
    from_scan = [eg for eg in rows if eg.get("_annotator_id") == SCAN_ANNOTATOR]
    seen = set()
    for eg in from_scan or rows:
        if eg.get("answer") == "ignore" and (eg.get("meta") or {}).get("crossed_out"):
            # Crossed out on paper: nothing to review
            continue
        task = {
            "text": eg["text"],
            "tokens": eg.get("tokens", []),
            "spans": eg.get("spans", []),
            "meta": eg.get("meta", {}),
        }
        if eg.get("scan"):
            task["scan"] = eg["scan"]
        # Pages printed with suggestions: what was printed, for the agent
        if eg.get("printed_spans") is not None:
            task["printed_spans"] = eg["printed_spans"]
            task["strike_color"] = eg.get("strike_color", "red")
        task = set_hashes(task, input_keys=("text",), task_keys=("spans",), overwrite=True)
        if task["_input_hash"] in seen:
            continue
        seen.add(task["_input_hash"])
        yield task


@task_recipe(
    title="Review highlighter annotations",
    description="Review named entities read from scans of pages annotated with highlighter pens, with the scan next to the text and the labels in the colors of the pens. Assign the review agent to have a model check them too.",
    view_id="blocks:ner_manual,image",
    category="text",
    field_props={
        "dataset": props.dataset_choice,
        "input": Props(
            title="Annotations from the scans",
            description="Dataset that the Read highlighter scans action saved the annotations to.",
        ),
        "label": ChoiceProps(
            title="Labels and pen colors",
            description='A labels asset with the color of each label\'s highlighter in its `meta`, like `{"color": "yellow"}`, or a JSON object of labels and colors. The labels are shown in the same colors.',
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
        "hide_scan": BoolProps(
            title="Hide the scan until clicked",
            description="Fold the part of the scan with the text away under \"Show the scan\". Turn it off to always show the scan under the text.",
        ),
    },
    cli_names={"label-labels": "label-scheme", "label-str": "label-colors"},
)
def paper_scans_review(
    *,
    dataset: Dataset[Literal["ner"]],
    input: InputDataset,
    label: Union[Labels, str],
    hide_scan: bool = True,
    settings: AnnotationSettings = AnnotationSettings(),
) -> RecipeSettingsType:
    from prodigy.errors import RecipeError
    from prodigy.structured_types import SpansManualExample

    from ..util import color_theme, resolve_labels

    try:
        scheme, colors = resolve_labels(label)
    except ValueError as exc:
        raise RecipeError(str(exc)) from None
    definitions = scheme.definitions()
    rows = load_rows(input)
    strike_colors = sorted({eg.get("strike_color", "red") for eg in rows if eg.get("printed_spans") is not None})
    template = SCAN_TEMPLATE_HIDDEN if hide_scan else SCAN_TEMPLATE_SHOWN
    blocks = [{"view_id": "ner_manual"}, {"view_id": "html", "html_template": template}]
    config: Dict[str, Any] = {
        "blocks": blocks,
        "labels": scheme.names(),
        "label_definitions": definitions,
        "custom_theme": color_theme(colors),
        "global_css": GLOBAL_CSS,
    }
    if settings.instructions is None:
        # The agent reads these too, as the task's instructions
        config["instructions"] = INSTRUCTIONS.format(label_table=label_table(colors, definitions))
        if strike_colors:
            config["instructions"] += CORRECTIONS_INSTRUCTIONS.format(strike=" or ".join(strike_colors))
    return {
        "dataset": dataset.name,
        "stream": review_stream(rows),
        "view_id": "blocks",
        "parse_as": SpansManualExample,
        "exclude": settings.exclude_names,
        "config": settings.prodigy_config(**config),
    }
