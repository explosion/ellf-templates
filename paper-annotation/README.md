# Ellf Template: Span Annotation with Paper and Highlighter Pens

Annotate named entities on paper with colored highlighter pens. A script prints your texts as PDFs with corner markers and a QR code on every page. You highlight each label in its own color, scan or photograph the pages, and an action reads the highlights back into a named entity dataset, with computer vision and the printed layout, so it needs no OCR or model. A Gemini agent then compares each text with its scan and fixes what the reading got wrong, and you can review the results in Prodigy with the scan under each text.

*Exported from [Ellf](https://ellf.ai) on 2026-12-06. Import it with the
[`/ellf-template`](https://ellf.ai/docs/modules#template) skill, or set it up by hand
with the commands below.*

<img width="2050" height="750" alt="Photos of annotation and scanning" src="https://github.com/user-attachments/assets/3be7b29f-a8dd-4ea0-bd04-95afa89bb4ad" />

## How it works

1. **Print**: [`scripts/generate_pdfs.py`](scripts/generate_pdfs.py) lays out your texts on A4 or Letter pages with wide line spacing for the pens. Next to the PDF, it writes a `.layout.json` file with the position of every printed character. Each page has:
   - four ArUco markers in its corners, to straighten a photo of it
   - a QR code with its page ID, so the scans can be in any order
   - a legend of the labels and their pen colors, with optional boxes to calibrate the colors
   - a footer that maps the numbered texts to their `meta`
2. **Highlight**: mark each name with the pen of its label.
3. **Scan**: photos from a phone or a scanner app work, and so do flatbed scans and multi-page PDFs.
4. **Read the scans** (action `Read scans`): straightens each page with its markers and identifies it by its QR code. It then measures how much of each printed character is covered by each pen's color, relative to the paper around it, so shadows and warm light don't matter. Words that are mostly highlighted become spans, aligned to spaCy tokens. It trims pen strokes that ran over into the next word or onto punctuation and drops possessive `'s`. This takes a second or two per page, on CPU. The examples are saved as annotations by `paper-scan`, with a crop of the scan for review.
5. **Review** (task `Review scans`): the spans read from the scan are pre-highlighted in the colors of your pens, with the scan of the text underneath. The `Scan review agent` checks each text against its scan with a Gemini model. People can review alongside it or after it.

## Workflow

```mermaid
flowchart LR
    accTitle: Paper and highlighter annotation workflow
    accDescr: Texts are printed as PDFs with a layout file, highlighted on paper and scanned. The Read scans action turns the scans into the paper_scans dataset, which the Review scans task serves to the Scan review agent and to people, who save to paper_reviewed.
    texts[(Texts)] --> script[generate_pdfs.py]
    script --> pdf[Printed PDF]
    script --> layout[(Layout file)]
    pdf --> paper[Highlight on paper] --> scans[(highlighter-scans)]
    layout --> scans
    scans --> read[Read scans]
    labels[(highlighter-labels)] --> read
    read --> extracted[(paper_scans)]
    extracted --> review[Review scans]
    agent[Scan review agent] -. annotates .-> review
    review --> reviewed[(paper_reviewed)]
```

## Overview

| Resource | Type | Name | Provided by | Details |
|---|---|---|---|---|
| Project | project | Paper Annotation | user picks name | [below](#project) |
| Texts to print | local file | `ag-news-sci-tech-500-1.0.0.jsonl` | template sample or user | [assets/input/ag-news-sci-tech-500-1.0.0.jsonl](assets/input/ag-news-sci-tech-500-1.0.0.jsonl) |
| Label scheme with pen colors | asset (`labels`) | highlighter-labels | template or user | [assets/labels.json](assets/labels.json) |
| Scans and layout files | asset (`input`) | highlighter-scans | template sample or user | [assets/input/highlighter-scans](assets/input/highlighter-scans) |
| Gemini API key | secret | GEMINI_API_KEY | user | [What you need to provide](#what-you-need-to-provide) |
| Custom recipes | package | paper-annotation | template | [recipes/paper_annotation](recipes/paper_annotation) |
| Annotations read from the scans | dataset (`ner`) | paper_scans | created empty, filled by `Read scans` | [Datasets](#datasets) |
| Reviewed annotations | dataset (`ner`) | paper_reviewed | created empty, filled by `Review scans` | [Datasets](#datasets) |
| Read the scans | action | Read scans | template | [Actions](#actions) |
| Review | task | Review scans | template | [Tasks](#tasks) |
| Review agent | agent | Scan review agent | template | [Agents](#agents) |
| Plan | plan | project_plan | template | [plans/project_plan.md](plans/project_plan.md) |
| Local scripts | scripts | | template | [Scripts](#scripts) |

## What you need to provide

- **Texts** to print, as JSONL with a `text` and optional `meta` per line. The `meta` values are printed in the page footer, so you can trace each printed text to its source. They stay on your machine: the layout file carries them to the cluster. The sample is 500 science and technology news texts from the [AG News](https://huggingface.co/datasets/fancyzhx/ag_news) test set.

  ```json
  {"text": "Intel Shrinks Transistor Size By 30 pinkUZI writes \"Intel will announce that it has crammed 500 million transistors on to a single memory chip, shrinking them in size by 30.", "meta": {"source": "ag_news", "split": "test", "row": 910}}
  ```

- **Labels and pen colors** ([`assets/labels.json`](assets/labels.json)): a label scheme with the color of each label's highlighter in its `meta`. Update it with your own labels and pens. Each label needs a color of its own, and colors with clearly different hues work best: yellow, pink, blue and green, for example, rather than yellow and orange. The definitions are shown to the review agent and, as tooltips, to people.

  | Label | Highlighter | Covers |
  |---|---|---|
  | `PERSON` | yellow | People, online handles and performing groups |
  | `ORG` | pink | Companies, agencies, institutions, news agencies, stock tickers |
  | `PRODUCT` | blue | Hardware, software, online services, vehicles, rockets, drugs |
  | `GPE` | green | Countries, states, cities |

  ```json
  {"PERSON": {"description": "People, ...", "meta": {"color": "yellow"}}}
  ```

  Colors can be `yellow`, `orange`, `pink`, `red`, `purple`, `blue`, `green` or a hex code. With unusual pens, swipe each one through its box in the page header: the action then reads the colors from the page.
- **Scans** (`highlighter-scans`): photos or scans of the highlighted pages, as JPEG, PNG or PDF files, in one folder with the `.layout.json` file of the printed PDF. Each photo needs to show the whole page with its four corner markers. The sample in [`assets/input/highlighter-scans`](assets/input/highlighter-scans) is one highlighted page (5 texts) scanned with a phone's scanner app, with the layout file of its batch: the first 20 sample texts, printed with the script's defaults. Try the workflow with it, then replace it with your own scans.
- **Gemini API key** for the review agent, as the secret `GEMINI_API_KEY`: never included; create it with `ellf secrets create`.

## Customize

- **Page layout**: `scripts/generate_pdfs.py --font-size 14 --line-height 2.2 --page-size letter`. Keep the line height at 1.8 or more, so strokes on one line don't reach the next. `--font` takes a built-in PDF font or the path to a `.ttf` file. `--no-swatches` leaves out the calibration boxes.
- **Batches**: `--max-docs 20 --start 20 --name news-2` prints the next 20 texts. Every batch gets its own ID and layout file, and the action reads any number of them at once.
- **Long texts**: `--paragraphs` on the action makes one example per paragraph, each with its own crop of the scan.
- **Reading thresholds**: the action's advanced settings set how much of a word has to be highlighted (`--token-coverage`), how much of the space between two words for them to be one span (`--gap-coverage`), and how colorful a pixel has to be to count (`--min-chroma`).
- **The scan in the task**: `--no-hide-scan` shows it under every text. Leave it out to fold the scan away under "Show the scan", for texts that are easy to check without it.
- **The agent's role**: by default it keeps what was highlighted on paper and only fixes how it was read. With `--correct-annotator`, it also corrects the annotator against the label definitions.
- **The agent's model**: `--model` takes any Gemini model that reads images. Compare models on your own scans with [`scripts/benchmark_review_agent.py`](scripts/benchmark_review_agent.py) first.

### Pages you didn't print with the script

The recipes rely on the script's pages: the markers to straighten a photo, the QR code to know which page it is, and the layout file to know where each character is printed. To read highlights on existing printouts, such as articles, book pages or forms, replace those three parts in [`scan.py`](recipes/paper_annotation/paper_annotation/scan.py) and keep the rest. Measuring pen color per character, turning coverage into spans, and the review task and agent work the same.

1. **Straighten the page** without markers: replace `detect_markers` with the page outline, the largest four-cornered contour (`cv2.findContours` and `cv2.approxPolyDP`), and pass its corners to `warp_to_page`. For a flatbed scan that's already straight, skip this step.
2. **Find the text and its positions** with OCR on the straightened page instead of the layout file. Word boxes from an OCR engine that installs with pip, such as Docling or RapidOCR, can become the layout's blocks and lines, with each word's width split evenly across its characters. `read_page` then measures the pens under those boxes as it does for printed pages. Add the OCR package to `requirements.in`, since packages that need a system binary, like Tesseract, can't be installed when the recipes are published.
3. **Identify the text**: without page IDs, each page is one example, with the OCR text as its text. If you have the source texts, align the OCR text to them, for example with `difflib`, and map the spans across, so OCR errors don't end up in the dataset.

Highlights change how text looks to OCR, so run it on the page before you mark it, or check that the highlighted words come out right. The agent is worth more here, since OCR and the page outline add errors the printed layout avoids.

### Correcting annotations on paper

The workflow starts from blank pages, but it can also print suggestions to correct, such as a model's predictions or an earlier round of annotations, like `ner.correct` on paper. Annotators then cross out what's wrong and highlight what's missing. Crossing out also lets them take back their own highlights.

1. **Print the suggestions**: let [`generate_pdfs.py`](scripts/generate_pdfs.py) read `spans` from the input JSONL, in Prodigy's format, and draw each one so it can't be mistaken for a pen: a thin gray box around the words with the label in small type above it. Store the spans per text in the layout file, so the action knows what was printed.
2. **Mark the corrections**: leave a correct span as it is. Cross out a wrong one, or a highlight made by mistake, with a fine pen in a color no label uses, such as red. For a wrong label, cross out the span and highlight it in the right color. Highlight missing names as usual.
3. **Read the corrections**: add the crossing-out pen to `PenColors` in [`scan.py`](recipes/paper_annotation/paper_annotation/scan.py) as a color that removes instead of labels, with its own coverage threshold: a line through the words covers far less of them than a highlight. The spans of a text are then the printed ones, minus those crossed out, plus the highlights, with a highlight over a printed span changing its label. Keep the printed spans in the example's `meta`, so the review can show what changed.
4. **Review**: the task works as it is. Add a line to the agent's prompt in [`agent.py`](recipes/paper_annotation/paper_annotation/recipes/agent.py) that gray boxes are printed suggestions and red lines remove a span or highlight, so it reads the scan the same way.

A crossing-out line is thinner than a highlight and easier to miss, so check a few scans by hand before relying on the reading.

## Setup

Run the commands from this directory: they read `assets/`, `scripts/` and `recipes/` by relative path.

### Print and scan

```bash
pip install -r scripts/requirements.txt
python scripts/generate_pdfs.py assets/input/ag-news-sci-tech-500-1.0.0.jsonl output --labels assets/labels.json --max-docs 20 --name news-1
```

Print `output/news-1.pdf` at 100% scale, highlight it, then put your scans in a folder together with `output/news-1.layout.json`. To try the workflow first, skip this step and publish the sample in `assets/input/highlighter-scans`.

To test changes to the reading without printing, [`scripts/simulate_scans.py`](scripts/simulate_scans.py) makes photos of highlighted pages, with the correct spans in `gold.jsonl`:

```bash
python scripts/simulate_scans.py output/news-1.pdf output/news-1.layout.json output/simulated --labels assets/labels.json
cp output/news-1.layout.json output/simulated/
```

### Project

```bash
ellf projects create "Paper Annotation" "Annotate named entities on paper with highlighter pens, and turn the scans into a reviewed NER dataset."
ellf config project "Paper Annotation"
```

### Recipes

```bash
ellf publish code recipes/paper_annotation
```

### Assets

```bash
ellf publish data assets/labels.json --kind labels --name "highlighter-labels" --version 1.0.0
ellf publish data assets/input/highlighter-scans --kind input --name "highlighter-scans" --version 1.0.0
ellf secrets create GEMINI_API_KEY  # prompts for the key
```

For your own scans, publish their folder instead of the sample. For each new batch, publish the folder again with a new version, or under a new name.

### Datasets

`Read scans` writes `paper_scans`, which `Review scans` reads. `Review scans` and the agent write `paper_reviewed`.

```bash
ellf datasets create "paper_scans" --kind ner
ellf datasets create "paper_reviewed" --kind ner
```

## Actions

### Read scans

Reads the highlights in the scans and saves one example per text to `paper_scans`, as annotations by `paper-scan`. Texts that continue on a page that wasn't scanned are skipped and listed in the log.

```bash
ellf actions create paper_scans_read --name "Read scans" --dataset "paper_scans" --scans "highlighter-scans" --label-scheme "highlighter-labels" --no-start
```

| Argument | Value | Notes |
|---|---|---|
| `--scans` | highlighter-scans | the scans and the layout files |
| `--label-scheme` | highlighter-labels | or `--label-colors '{"PERSON": "yellow", ...}'` |
| `--layout` | | an asset with the layout files, if they aren't in the scans asset |
| `--lang` | en | the language of the texts, for spaCy's tokenizer |
| `--paragraphs` | | one example per paragraph |

Its log lists every scan with the page it shows, how many markers it found and the pens calibrated on it, and then the spans per label.

## Tasks

### Review scans

The texts from `paper_scans`, with their highlights as suggestions in the colors of the pens and the scan underneath. The annotation instructions are generated from the label scheme, with a table of the labels and pens and a list of the mistakes to look out for. The agent reads them too. Texts already answered in `paper_reviewed`, by the agent or a person, aren't shown again.

**Create after:** `Read scans` has run. The task loads `paper_scans` when it starts.

```bash
ellf tasks create paper_scans_review --name "Review scans" --dataset "paper_reviewed" --input "paper_scans" --label-scheme "highlighter-labels" --no-hide-scan --no-start
```

| Argument | Value | Notes |
|---|---|---|
| `--input` | paper_scans | the dataset `Read scans` wrote |
| `--label-scheme` | highlighter-labels | or `--label-colors`, the same as the action |
| `--no-hide-scan` | | always show the scan; leave it out to fold it away |

Your own instructions, with `--settings.instructions`, replace the generated ones.

## Agents

### Scan review agent

Checks each text of `Review scans` against its scan with Gemini and corrects the spans, saving its answers to `paper_reviewed`. Its notes on what it changed are in each answer's `meta.review_note`. Texts without a scan, or with a scan it can't read, are left to people. It stops after 5 idle minutes.

```bash
ellf agents create paper_scans_agent --name "Scan review agent" --api-key GEMINI_API_KEY --idle-shutdown-seconds 300 --no-start
ellf agents assign "Scan review agent" --task "Review scans"
```

| Argument | Value | Notes |
|---|---|---|
| `--api-key` | GEMINI_API_KEY | the secret with your Gemini API key |
| `--model` | gemini-3.8-flash | any Gemini model that reads images |
| `--correct-annotator` | | also correct the annotator, not only the reading |

The default model is `gemini-3.8-flash`. In a small benchmark with planted reading errors, Flash left correct texts unchanged and fixed the errors. Flash-Lite re-annotated the texts instead of checking them, adding names that weren't highlighted.

## Plans

```bash
ellf plans write project_plan --file plans/project_plan.md
```

Plans link to resources with `@@Type/name@@` placeholders. After everything is
created, replace each with a concept link to the new resource's id (the
`/ellf-template` skill does this for you).

## Scripts

Local scripts for the steps outside Ellf. Install their requirements with `pip install -r scripts/requirements.txt`.

| Script | What it does |
|---|---|
| [`generate_pdfs.py`](scripts/generate_pdfs.py) | Prints texts as PDF pages with markers, QR codes and a pen legend, and writes the layout file |
| [`simulate_scans.py`](scripts/simulate_scans.py) | Makes simulated photos of highlighted pages, with the correct spans, to test the reading without printing |
| [`benchmark_review_agent.py`](scripts/benchmark_review_agent.py) | Compares Gemini models as the review agent on your scans: correct texts kept and planted reading errors fixed, time and tokens per text. Needs the recipe package installed and a Gemini API key |

## Next steps

- **Train a model**: with the built-in `train` action on `paper_reviewed`.
- **Measure the reading**: review a sample by hand and compare it with `paper_scans`.

---

*Exported: 2026-12-06T08:45:49Z &middot; Template format: 1 &middot; Ellf CLI: 26.0.8 &middot; Recipe packages: paper-annotation 0.1.1 &middot; Exported with: Claude Code 2.1.337 (claude-opus-5-5)*
