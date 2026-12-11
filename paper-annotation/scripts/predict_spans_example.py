"""Add a spaCy pipeline's entity predictions to a JSONL file of texts, as
"spans" in Prodigy's format, to print as suggestions to correct with
`generate_pdfs.py --spans`.

Only entities whose label is in the label scheme are kept: the default
pipeline, en_core_web_sm, predicts OntoNotes labels, and PERSON, ORG, PRODUCT
and GPE are among them. Any spans already in the input are replaced; the other
fields, like "meta", are kept.

    python -m spacy download en_core_web_sm
    python scripts/predict_spans_example.py assets/input/ag-news-sci-tech-500-1.0.0.jsonl \
        output/predictions.jsonl --labels assets/labels.json --max-docs 20
"""

import argparse
import json
from collections import Counter
from pathlib import Path

import spacy

from generate_pdfs import read_labels


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", type=Path, help="JSONL file with a \"text\" per line")
    parser.add_argument("output", type=Path, help="JSONL file to write, with the predicted \"spans\"")
    parser.add_argument("--labels", required=True, help="Label scheme JSON or comma-separated labels to keep")
    parser.add_argument("--model", default="en_core_web_sm", help="spaCy pipeline to predict with (default: en_core_web_sm)")
    parser.add_argument("--max-docs", type=int, default=None, help="Only read the first N texts")
    parser.add_argument("--batch-size", type=int, default=64)
    args = parser.parse_args()

    labels = read_labels(args.labels)
    nlp = spacy.load(args.model)
    unknown = [label for label in labels if label not in nlp.get_pipe("ner").labels]
    if unknown:
        print(f"{args.model} doesn't predict {', '.join(unknown)}: those labels get no suggestions")

    with args.input.open(encoding="utf8") as f:
        examples = [json.loads(line) for line in f if line.strip()]
    examples = examples[: args.max_docs] if args.max_docs else examples

    kept, dropped = Counter(), Counter()
    texts = (eg["text"] for eg in examples)
    for eg, doc in zip(examples, nlp.pipe(texts, batch_size=args.batch_size)):
        eg["spans"] = []
        for ent in doc.ents:
            if ent.label_ not in labels:
                dropped[ent.label_] += 1
                continue
            kept[ent.label_] += 1
            eg["spans"].append({
                "start": ent.start_char, "end": ent.end_char, "label": ent.label_,
                "token_start": ent.start, "token_end": ent.end - 1,
            })

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf8") as out:
        for eg in examples:
            out.write(json.dumps(eg, ensure_ascii=False) + "\n")
    print(f"Wrote {len(examples)} texts with {sum(kept.values())} spans to {args.output}")
    print("Kept: " + (", ".join(f"{label} {n}" for label, n in kept.most_common()) or "none"))
    if dropped:
        print("Left out (not in the labels): " + ", ".join(f"{label} {n}" for label, n in dropped.most_common()))


if __name__ == "__main__":
    main()
