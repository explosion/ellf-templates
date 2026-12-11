# NLP Project Plan: Span annotation with paper and highlighter pens

## Problem Statement
Let people annotate named entities on paper with highlighter pens, one color per label, and turn scans of the pages into a reviewed NER dataset in @@Projects/Paper Annotation@@ that can train or evaluate models.

## Pipeline Overview
1. **Print** (`scripts/generate_pdfs.py`, local): texts → PDF with ArUco corner markers, a page-ID QR code, a legend of the labels with a box per label for its pen (no colors printed: they're set in step 3), and a `.layout.json` with every character's position.
2. **Highlight and scan** (people): phone photos, scanner apps or flatbed scans, in any order.
3. **Read scans** (@@Actions/Read scans@@, recipe `paper_scans_read`): computer vision, no model and no OCR. It straightens each page with its markers, reads the page ID, normalizes the paper color, and classifies each pixel's hue against the pens. Per-character coverage becomes token spans (spaCy tokens) and is trimmed for pen overshoot. Output: @@Datasets/paper_scans@@, annotations by `paper-scan` with a crop of the scan per text.
4. **Review** (@@Tasks/Review scans@@, recipe `paper_scans_review`): `ner_manual` with the scan crop under the text. Labels are in the pens' colors, and the instructions are generated from the label scheme. Answers go to @@Datasets/paper_reviewed@@.
5. **Agent review** (@@Agents/Scan review agent@@, recipe `paper_scans_agent`): Gemini with the scan crop, text and spans. It fixes reading errors and by default keeps the annotator's decisions.

**Optional: correcting pre-highlighted entities.** With `--spans`, step 1 prints the input's spans (Prodigy format, e.g. from `scripts/predict_spans_example.py` with spaCy's `en_core_web_sm`, or a dataset export from the built-in `spacy_annotate` or `llm_annotate` actions) as gray brackets with the label above the words, b/w-printable, and records them in the layout file; the legend gets a "Cross out" box for the crossing-out pen. Annotators cross out wrong suggestions with a pen in a color none of the highlighters have, usually an X on the label, and highlight missing names; a highlight over a suggestion replaces it. An X over a highlight drops it, and a big X over a whole text saves it with the answer `ignore`, left out of the review. Step 3 keeps suggestions that weren't crossed out or highlighted over and stores them in `printed_spans`, with a summary in `meta.corrections`; steps 4 and 5 add instructions for pre-highlighted texts. Without `--spans` nothing changes.

## Data Strategy
- Texts to print: they stay local and only reach the cluster inside the layout file. The template's sample is 500 short AG News science and technology texts (median 225 characters), about 5 per A4 page at 13 pt with double line height.
- Scans: @@Assets/highlighter-scans@@, one folder with the scans and the layout file of each printed batch. Publish each new batch as a new version.
- Start with one batch of about 20 texts (4 pages) to try the pens and time the highlighting.

## Annotation Plan
- Labels (@@Assets/highlighter-labels@@): PERSON (yellow), ORG (pink), PRODUCT (blue), GPE (green), with the color of each in `meta.color` of the label scheme. Pens with clearly different hues read best.
- Pilot: highlight the first batch, time a page, and note what felt slow or unclear before printing more.

## Evaluation Strategy
- **Reading accuracy**: exact-match span precision, recall and F-score of @@Datasets/paper_scans@@ against a hand-checked sample. The errors to expect are names next to each other in the same color whose strokes touch (read as one span), strokes over a hyphen joining two names, and very faint strokes.
- **Corrections of pre-highlighted pages**: check by hand what was read as crossed out on a few scans (`python -m paper_annotation.scan <layout> <scans> --labels labels.json --debug debug/` lists it per text). A pen close in color to a highlighter, like red and pink, makes X's over that highlighter's highlights the easiest to miss.
- **Agent**: compare @@Datasets/paper_reviewed@@ with the hand-checked sample. `scripts/benchmark_review_agent.py` plants reading errors in correct spans (overshoot, stopping short, a missed highlight, a wrong color) and measures how many a model fixes and how many correct texts it leaves alone, to compare models before a larger batch.

## Roadmap
- [ ] Print the first batch, highlight it and scan it
- [ ] Publish the scans and run @@Actions/Read scans@@
- [ ] Check a sample of the reading by hand
- [ ] Review with @@Agents/Scan review agent@@ and people in @@Tasks/Review scans@@
- [ ] Decide on batch size and pens from the pilot, then print more
- [ ] Train or evaluate a model on @@Datasets/paper_reviewed@@

## Next Steps
Start with the first item of the roadmap.

## Decision Log
- **Extraction method**: computer vision with the printed layout instead of a vision LLM. _Rationale: the script knows where every character is printed, so reading the pen color under it takes about a second per page on CPU, at no cost, and is deterministic. An LLM would cost money per page and need fuzzy offset alignment._
- **Model use**: Gemini only for the review agent, defaulting to `gemini-3.8-flash`. _Rationale: in a small benchmark with planted reading errors, Flash left correct texts unchanged and fixed the errors, while Flash-Lite re-annotated the texts instead of checking them, adding names that weren't highlighted._
- **Agent role**: faithful to the paper by default, with `--correct-annotator` as an option. _Rationale: the paper annotations are the annotator's decisions; the agent's job is catching reading errors._
- **Calibration boxes**: optional, with `--no-swatches` in the script. _Rationale: default hues read yellow, pink, blue and green equally well; the boxes help with pens of close or unusual colors._
- **Paragraph splitting**: in the action (`--paragraphs`), not the task. _Rationale: each paragraph needs its own scan crop, which only the action can make._
- **Correcting on paper**: not built in. _Rationale: printing suggestions and reading crossed-out spans takes changes to the script and the reading; the README describes them, as a way to correct a model's predictions on paper._
- **Pages not printed by the script**: not supported out of the box. _Rationale: without markers, QR code and layout file, reading needs OCR for the text positions; the README describes how to adapt the recipes._
