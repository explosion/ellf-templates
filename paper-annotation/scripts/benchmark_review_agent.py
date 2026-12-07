"""Benchmark Gemini models as the scan review agent: how often they keep
correct spans as they are, and how often they fix a reading error planted in
them, with the agent's own prompt and parsing.

For each text, the model sees the scan crop twice: once with the spans as
read (correct, so they should come back unchanged) and once with one planted
reading error (pen overshoot onto the next word, a stroke stopping short, a
missed highlight or a wrong color), which it should fix.

    python scripts/benchmark_review_agent.py assets/input/highlighter-scans \
        assets/input/highlighter-scans --labels assets/labels.json \
        --models gemini-3.5-flash-lite gemini-3.8-flash

The spans read from the scans are taken as correct, so check them first, or
pass --gold with a JSONL of {"text", "spans"} to compare with instead. Needs
the recipe package installed and GEMINI_API_KEY set (or --key-file).
"""

import argparse
import asyncio
import base64
import json
import random
import statistics
import time
from pathlib import Path

import httpx
import spacy

from paper_annotation import scan as scan_lib
from paper_annotation.recipes import agent as agent_lib
from paper_annotation.recipes.review import INSTRUCTIONS, label_table


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("layout", type=Path, help="Layout file or directory")
    parser.add_argument("scans", type=Path, nargs="+", help="Scan files or directories")
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--gold", type=Path, help="JSONL with the correct spans per text, matched by text")
    parser.add_argument("--models", nargs="+", default=[agent_lib.DEFAULT_MODEL])
    parser.add_argument("--thinking-level", default="default")
    parser.add_argument("--key-file", type=Path)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--output", type=Path, help="JSONL with every answer")
    args = parser.parse_args()

    import os

    key = args.key_file.read_text().strip() if args.key_file else os.environ.get("GEMINI_API_KEY", "")
    if not key:
        raise SystemExit("Set GEMINI_API_KEY or pass --key-file")
    scheme_json = json.loads(args.labels.read_text(encoding="utf8"))
    colors = scan_lib.label_colors(scheme_json)
    layouts = scan_lib.Layouts(scan_lib.Layout.from_path(p) for p in scan_lib.iter_layout_files(args.layout))
    files = [f for path in args.scans for f in scan_lib.iter_scan_files(path)]
    nlp = spacy.blank("en")
    result = scan_lib.process_scans(
        scan_lib.iter_scan_images(files), layouts, colors, tokenizer=scan_lib.spacy_tokenizer(nlp), log=lambda m: None
    )
    gold = {}
    if args.gold:
        for line in args.gold.open(encoding="utf8"):
            eg = json.loads(line)
            gold[eg["text"]] = [(s["start"], s["end"], s["label"]) for s in eg["spans"]]
    config = review_config(scheme_json, colors)
    rng = random.Random(args.seed)
    cases = []
    for eg in result.examples:
        spans = gold.get(eg["text"], [(s["start"], s["end"], s["label"]) for s in eg["spans"]])
        task = make_task(eg, spans)
        cases.append({"kind": "clean", "error": None, "task": task, "gold": spans})
        planted = plant_error(eg, spans, list(colors), rng)
        if planted:
            error, wrong = planted
            cases.append({"kind": "planted", "error": error, "task": make_task(eg, wrong), "gold": spans})
    print(f"{len(result.examples)} texts, {len(cases)} cases")
    rows = []
    for model in args.models:
        answers = asyncio.run(run_model(model, key, cases, config, args.thinking_level, args.concurrency))
        rows.append(summarize(model, cases, answers))
        if args.output:
            with args.output.open("a", encoding="utf8") as f:
                for case, answer in zip(cases, answers):
                    f.write(json.dumps({"model": model, "kind": case["kind"], "error": case["error"], "text": case["task"]["input"]["text"], **answer}) + "\n")
    print()
    header = ["model", "kept clean", "fixed planted", "all correct", "span F", "failed", "median s", "in tok", "out tok"]
    print(" | ".join(header))
    for row in rows:
        print(" | ".join(str(row[h]) for h in header))


def review_config(scheme_json, colors):
    """The Prodigy config of the review task, as the agent gets it."""
    from ellf_pam_sdk.label_scheme import LabelScheme

    from paper_annotation.util import color_theme

    scheme = LabelScheme.from_json(scheme_json)
    definitions = scheme.definitions()
    return {
        "labels": scheme.names(),
        "label_definitions": definitions,
        "custom_theme": color_theme(colors),
        "instructions": INSTRUCTIONS.format(label_table=label_table(colors, definitions)),
    }


def make_task(eg, spans):
    tokens = eg["tokens"]
    task_spans = []
    for start, end, label in spans:
        covered = [t for t in tokens if t["start"] < end and t["end"] > start]
        if covered:
            task_spans.append(
                {"start": start, "end": end, "label": label, "token_start": covered[0]["id"], "token_end": covered[-1]["id"]}
            )
    jpeg = eg["_scan_jpeg"]
    return {
        "input": {"text": eg["text"]},
        "server_anns": {"spans": task_spans, "tokens": tokens},
        "extras": {"scan": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")},
        "meta": eg["meta"],
        "_view_id": "blocks",
    }


def plant_error(eg, spans, labels, rng):
    tokens = eg["tokens"]
    taken = {i for s, e, _ in spans for i, t in enumerate(tokens) if t["start"] < e and t["end"] > s}
    options = []
    for k, (start, end, label) in enumerate(spans):
        idx = [i for i, t in enumerate(tokens) if t["start"] < end and t["end"] > start]
        nxt = idx[-1] + 1
        if nxt < len(tokens) and nxt not in taken:
            options.append(("overshoot", k, (start, tokens[nxt]["end"], label)))
        if len(idx) > 1:
            options.append(("stopped short", k, (start, tokens[idx[-2]]["end"], label)))
        options.append(("missed", k, None))
        other = rng.choice([lab for lab in labels if lab != label])
        options.append(("wrong color", k, (start, end, other)))
    if not options:
        return None
    error, k, replacement = rng.choice(options)
    wrong = [s for j, s in enumerate(spans) if j != k]
    if replacement:
        wrong.insert(k, replacement)
    return error, wrong


async def run_model(model, key, cases, config, thinking_level, concurrency):
    from ellf_recipes_sdk import AgentLabels, AgentSettings, parse_response
    from ellf_recipes_sdk.agent.prompts import label_names

    prompt_config = AgentLabels().prompt_config(AgentSettings().prompt_config(config))
    url = f"{agent_lib.GEMINI_URL}/models/{model}:generateContent"
    sem = asyncio.Semaphore(concurrency)
    async with httpx.AsyncClient(headers={"x-goog-api-key": key}, timeout=120) as client:

        async def one(case):
            task = case["task"]
            prompt = agent_lib.build_prompt(task, prompt_config, False)
            image = await agent_lib.fetch_image(client, task["extras"]["scan"])
            generation = {"responseMimeType": "application/json", "temperature": 0}
            if thinking_level != "default":
                generation["thinkingConfig"] = {"thinkingLevel": thinking_level}
            body = {
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {"inline_data": {"mime_type": image[1], "data": base64.b64encode(image[0]).decode("ascii")}},
                            {"text": prompt},
                        ],
                    }
                ],
                "generationConfig": generation,
            }
            async with sem:
                t0 = time.time()
                for attempt in range(5):
                    response = await client.post(url, json=body)
                    if response.status_code in (429, 500, 503) and attempt < 4:
                        await asyncio.sleep(2 ** attempt * 2)
                        continue
                    break
                seconds = time.time() - t0
            if response.status_code != 200:
                return {"ok": False, "error": f"HTTP {response.status_code}: {response.text[:200]}", "seconds": seconds}
            data = response.json()
            usage = data.get("usageMetadata", {})
            try:
                raw = agent_lib.response_text(data)
                parsed = json.loads(agent_lib.strip_fences(raw))
                if parsed.get("unreadable"):
                    raise ValueError("unreadable")
                out = parse_response(
                    json.dumps({"spans": parsed.get("spans") or []}), task, "spans_manual", labels=label_names(prompt_config)
                )
                spans = [(s["start"], s["end"], s["label"]) for s in out["user_anns"]["spans"]]
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "error": str(exc)[:200], "seconds": seconds, "usage": usage}
            return {"ok": True, "spans": spans, "note": parsed.get("note"), "seconds": seconds, "usage": usage}

        return await asyncio.gather(*(one(case) for case in cases))


def summarize(model, cases, answers):
    def correct(case, answer):
        return answer["ok"] and set(map(tuple, answer["spans"])) == set(map(tuple, case["gold"]))

    clean = [(c, a) for c, a in zip(cases, answers) if c["kind"] == "clean"]
    planted = [(c, a) for c, a in zip(cases, answers) if c["kind"] == "planted"]
    tp = fp = fn = 0
    for c, a in zip(cases, answers):
        pred = set(map(tuple, a.get("spans") or []))
        gold = set(map(tuple, c["gold"]))
        tp += len(pred & gold)
        fp += len(pred - gold)
        fn += len(gold - pred)
    p, r = tp / max(1, tp + fp), tp / max(1, tp + fn)
    by_error = {}
    for c, a in planted:
        by_error.setdefault(c["error"], []).append(correct(c, a))
    print(f"\n{model}: fixed by error type: " + ", ".join(f"{e} {sum(v)}/{len(v)}" for e, v in sorted(by_error.items())))
    for c, a in clean + planted:
        if not correct(c, a):
            text = c["task"]["input"]["text"]
            show = lambda spans: [(text[s:e], lab) for s, e, lab in spans]  # noqa: E731
            print(f"  ✘ {c['kind']} {c['error'] or ''}: {a.get('error') or show(a['spans'])} | gold {show(c['gold'])}")
    usage = [a.get("usage") or {} for a in answers]
    return {
        "model": model,
        "kept clean": f"{sum(correct(c, a) for c, a in clean)}/{len(clean)}",
        "fixed planted": f"{sum(correct(c, a) for c, a in planted)}/{len(planted)}",
        "all correct": f"{sum(correct(c, a) for c, a in zip(cases, answers)) / len(cases):.0%}",
        "span F": f"{2 * p * r / max(1e-9, p + r):.3f}",
        "failed": sum(not a["ok"] for a in answers),
        "median s": f"{statistics.median(a['seconds'] for a in answers):.1f}",
        "in tok": round(statistics.mean(u.get("promptTokenCount", 0) for u in usage)),
        "out tok": round(statistics.mean(u.get("candidatesTokenCount", 0) + u.get("thoughtsTokenCount", 0) for u in usage)),
    }


if __name__ == "__main__":
    main()
