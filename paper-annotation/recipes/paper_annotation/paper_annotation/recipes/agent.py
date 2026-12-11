import asyncio
import base64
import json
import logging
import random
from dataclasses import dataclass
from typing import Any, Dict, List, Literal, Optional, Tuple

from ellf_recipes_sdk import (
    AgentIcon,
    AgentLabels,
    AgentSettings,
    Annotator,
    BoolProps,
    ChoiceProps,
    CustomTypeProps,
    FloatProps,
    IntProps,
    Props,
    Secret,
    TextProps,
    agent_recipe,
    ellf_type,
    props,
)

logger = logging.getLogger(__name__)

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_MODEL = "gemini-3.8-flash"

PROMPT = """\
You check named entity annotations that were made on paper. A person printed
the text below and marked names with highlighter pens, one color per label.
The page was scanned and the highlights were read automatically. The image
shows the part of the scan with this text.

<labels>
{labels}
</labels>
{guidelines}
<text>
{text}
</text>

{printed}<spans_read_from_scan>
{spans}
</spans_read_from_scan>

Compare the spans read from the scan with the highlights in the image. The
automatic reading can go wrong like this:
- a pen stroke that ran over into the next word or punctuation added it to a span
- a stroke that stopped short left the last word out
- two names next to each other with the same color became one span
- a faint highlight was missed, or a color was read as the wrong label
- something crossed out or scribbled over was read as a highlight
{printed_errors}{task}

Answer with JSON only, in this form:
{{"spans": [{{"text": "<exact text of the span>", "label": "<LABEL>", "occurrence": 0}}], "changed": true, "note": "<one short sentence on what you changed, or empty>"}}

List the spans in the order they appear in the text. "text" must be copied
exactly from the text. "occurrence" is 0 for the first time that string
appears in the text, 1 for the second, and so on. If the image is unreadable
or doesn't show this text, answer {{"unreadable": true}}.
"""

FAITHFUL_TASK = """
Return the spans as the person highlighted them on paper, with each label
given by the color of the highlight. Keep their decisions, even where you'd
annotate differently: only fix what the automatic reading got wrong.
"""

CORRECT_TASK = """
Return the spans as the person highlighted them on paper, with each label
given by the color of the highlight, and also correct clear mistakes against
the label definitions: a name that should have been highlighted but wasn't, a
highlight with the wrong color for its label, or one that includes words
that aren't part of the name.
"""


PRINTED = """\
This text was printed with suggestions to correct, such as a model's
predictions. Each suggestion is a thin gray bracket above its words, with the
label in small gray type at its start. They're print, not highlighter ink.
The person corrected them on paper:
- a correct suggestion was left alone, and stays
- a wrong suggestion was crossed out with a {strike} pen, usually with an X on
  its label or a line through its words, and is removed
- a highlight over a suggestion, crossed out or not, replaces it, for example
  to change its label or its boundaries
- a missing name was highlighted, and is added
- a highlight crossed out with the {strike} pen was a mistake, and is removed

<printed_suggestions>
{suggestions}
</printed_suggestions>

"""

PRINTED_ERRORS = """- a small or faint {strike} X or line on a suggestion or a highlight was missed, so it was kept
- a {strike} X on a neighboring label or highlight, or a line that ran on, removed a span that wasn't crossed out
"""

FAITHFUL_TASK_PRINTED = """
Return the spans as the person corrected them on paper: the suggestions they
didn't cross out or highlight over, and the highlights, with each label given
by the color of the highlight. Keep their decisions, even where you'd
annotate differently, including suggestions they left alone: only fix what
the automatic reading got wrong.
"""

CORRECT_TASK_PRINTED = """
Return the spans as the person corrected them on paper: the suggestions they
didn't cross out or highlight over, and the highlights, with each label given
by the color of the highlight. Also correct clear mistakes against the label
definitions, including wrong suggestions the person left alone: a name that
should be marked but isn't, a wrong label, or a span that includes words that
aren't part of the name.
"""


class GeminiAccountError(Exception):
    """The key or model can't be used: retrying won't help."""


class GeminiError(Exception):
    """A request that failed or that the model declined."""


@ellf_type(
    "paper-scans-agent-advanced-settings",
    title="Advanced settings",
    description="How often the agent checks for work, when it stops, how many texts it reviews at once and how much the model thinks. The defaults work for most runs.",
    props=CustomTypeProps(widget="collapsible"),
    field_props={
        "poll_interval": FloatProps(title="Poll interval (seconds)", min=0.1),
        "idle_shutdown_seconds": FloatProps(
            title="Idle shutdown (seconds)",
            min=0.0,
            description="Stops the agent after it's been idle for this many seconds (0 = keep running).",
        ),
        "concurrency": IntProps(
            title="Texts at once",
            description="How many texts of a batch to review at once, up to your API rate limit.",
            min=1,
            max=64,
        ),
        "thinking_level": ChoiceProps(
            title="Thinking level",
            description="How much a Gemini 3 model thinks before it answers. Less is faster and cheaper.",
            choice={
                "default": Props(title="The model's default"),
                "minimal": Props(title="Minimal"),
                "low": Props(title="Low"),
                "medium": Props(title="Medium"),
                "high": Props(title="High"),
            },
        ),
        "request_timeout": FloatProps(
            title="Request timeout (seconds)",
            description="How long to wait for the API before retrying.",
            min=1.0,
        ),
    },
)
@dataclass
class ScanAgentAdvancedSettings:
    poll_interval: float = 1.0
    idle_shutdown_seconds: float = 0.0
    concurrency: int = 4
    thinking_level: Literal["default", "minimal", "low", "medium", "high"] = "default"
    request_timeout: float = 60.0


@agent_recipe(
    title="Highlighter Scan Review Agent",
    description="Annotation agent powered by Google Gemini that checks named entities read from scans of pages annotated with highlighter pens, and fixes spans the reading got wrong. Assign it to a Review highlighter annotations task.",
    category="models",
    field_props={
        "api_key": Props(
            title="Gemini API key",
            description="Your Google AI API key, stored as an Ellf secret.",
        ),
        "model": TextProps(
            title="Gemini model name",
            description="A Gemini model that takes images. Flash-Lite models are cheaper, but tend to re-annotate the text instead of checking the reading.",
            placeholder=DEFAULT_MODEL,
            url="https://ai.google.dev/gemini-api/docs/models",
        ),
        "correct_annotator": BoolProps(
            title="Also correct the annotator",
            description="Fix clear mistakes against the label definitions too, like a name that wasn't highlighted. By default, the agent keeps what was highlighted on paper and only fixes how it was read.",
        ),
        "icon": props.icon,
    },
    cli_names={
        f"advanced.{name}": name
        for name in ("poll-interval", "idle-shutdown-seconds", "concurrency", "thinking-level", "request-timeout")
    },
)
def paper_scans_agent(
    *,
    api_key: Secret,
    model: str = DEFAULT_MODEL,
    correct_annotator: bool = False,
    labels: AgentLabels = AgentLabels(),
    icon: AgentIcon = "gemini",
    settings: AgentSettings = AgentSettings(),
    advanced: ScanAgentAdvancedSettings = ScanAgentAdvancedSettings(),
) -> Annotator:
    """Review the spans of a Review highlighter annotations task against the
    scan with a Gemini model.

    Contract:
        Raises:
            SystemExit: At startup, if the API rejects the key or the model;
                and while running, as soon as that happens. Tasks without a
                scan, with an unreadable scan, or whose requests keep failing
                are answered with ignore, which leaves them to people.
    """
    import httpx

    settings.load_instructions()
    labels.load_scheme()
    key = api_key.value()
    url = f"{GEMINI_URL}/models/{model}:generateContent"
    headers = {"x-goog-api-key": key}
    check_model(url, headers, model)
    client = httpx.AsyncClient(headers=headers, timeout=advanced.request_timeout)
    # Scans are fetched without the API key
    media_client = httpx.AsyncClient(timeout=advanced.request_timeout, follow_redirects=True)
    model_name = model

    async def ask(prompt: str, image: Tuple[bytes, str]) -> str:
        generation: Dict[str, Any] = {"responseMimeType": "application/json", "temperature": 0}
        if advanced.thinking_level != "default":
            generation["thinkingConfig"] = {"thinkingLevel": advanced.thinking_level}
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
        return await post_with_retries(client, url, body, model_name)

    async def annotate(task: dict, config: dict) -> dict:
        from ellf_recipes_sdk import parse_response

        text = (task.get("input") or {}).get("text")
        scan_url = (task.get("extras") or {}).get("scan") or task.get("scan")
        if not isinstance(text, str) or not scan_url:
            logger.warning("Task has no text or no scan, ignoring it")
            return {**task, "answer": "ignore"}
        try:
            image = await fetch_image(media_client, scan_url)
        except Exception as exc:  # noqa: BLE001 - any failure leaves it to people
            logger.warning("Could not load the scan, ignoring the task: %s", exc)
            return {**task, "answer": "ignore"}
        prompt_config = labels.prompt_config(settings.prompt_config(config or {}))
        prompt = build_prompt(task, prompt_config, correct_annotator)
        try:
            raw = await ask(prompt, image)
        except GeminiAccountError:
            raise
        except GeminiError as exc:
            logger.warning("Request failed, ignoring the task: %s", exc)
            return {**task, "answer": "ignore"}
        try:
            parsed = json.loads(strip_fences(raw))
        except json.JSONDecodeError:
            logger.warning("Could not parse the answer, ignoring the task: %s", raw[:200])
            return {**task, "answer": "ignore"}
        if not isinstance(parsed, dict) or parsed.get("unreadable"):
            logger.info("The model couldn't read the scan, leaving the task to people")
            return {**task, "answer": "ignore"}
        try:
            result = parse_response(
                json.dumps({"spans": parsed.get("spans") or []}),
                task,
                "spans_manual",
                model_name=model_name,
                labels=label_names(prompt_config) or None,
            )
        except (ValueError, KeyError) as exc:
            logger.warning("Could not use the answer, ignoring the task: %s", exc)
            return {**task, "answer": "ignore"}
        note = parsed.get("note")
        if isinstance(note, str) and note.strip():
            result["meta"] = {**(task.get("meta") or {}), "review_note": note.strip()}
        return result

    return stop_on_account_error(annotate)


def build_prompt(task: Dict[str, Any], config: Dict[str, Any], correct_annotator: bool) -> str:
    from ellf_recipes_sdk.agent.prompts import label_names as names_of

    text = task["input"]["text"]
    anns = task.get("user_anns") or task.get("server_anns") or {}
    spans = [{"text": text[s["start"] : s["end"]], "label": s["label"]} for s in anns.get("spans") or []]
    definitions = config.get("label_definitions") or {}
    extras = task.get("extras") or {}
    printed = extras.get("printed_spans", task.get("printed_spans"))
    strike = extras.get("strike_color") or task.get("strike_color") or "red"
    lines = []
    for name in names_of(config):
        line = f"- {name}"
        pen = pen_colors(config).get(name)
        if pen:
            line += f" (highlighter: {pen})"
        definition = definitions.get(name) or {}
        if definition.get("description"):
            line += f": {definition['description']}"
        if definition.get("do_not_mark"):
            line += " Not: " + "; ".join(definition["do_not_mark"])
        lines.append(line)
    guidelines = config.get("guidelines")
    if printed is not None:
        suggestions = [{"text": text[s["start"] : s["end"]], "label": s["label"]} for s in printed]
        printed_block = PRINTED.format(strike=strike, suggestions=json.dumps(suggestions, ensure_ascii=False, indent=1))
        task_text = CORRECT_TASK_PRINTED if correct_annotator else FAITHFUL_TASK_PRINTED
    else:
        printed_block = ""
        task_text = CORRECT_TASK if correct_annotator else FAITHFUL_TASK
    return PROMPT.format(
        labels="\n".join(lines),
        guidelines=f"\n<guidelines>\n{guidelines}\n</guidelines>\n" if guidelines else "",
        text=text,
        printed=printed_block,
        spans=json.dumps(spans, ensure_ascii=False, indent=1),
        printed_errors=PRINTED_ERRORS.format(strike=strike) if printed is not None else "",
        task=task_text,
    )


def pen_colors(config: Dict[str, Any]) -> Dict[str, str]:
    """The pen color names, from the label table in the task's instructions
    (the theme only has the lighter shades shown in the app)."""
    import re

    out = {}
    for match in re.finditer(r"\| \*\*([^*]+)\*\* \| <span[^>]*>([^<]+)</span>", str(config.get("guidelines") or config.get("instructions") or "")):
        out[match.group(1)] = match.group(2)
    return out


def label_names(config: Dict[str, Any]) -> List[str]:
    from ellf_recipes_sdk.agent.prompts import label_names as names_of

    return names_of(config)


def strip_fences(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[1] if "\n" in raw else ""
        raw = raw.rsplit("```", 1)[0]
    return raw.strip()


async def fetch_image(client: Any, url: str) -> Tuple[bytes, str]:
    if url.startswith("data:"):
        header, data = url.split(",", 1)
        mimetype = header[5:].split(";")[0] or "image/jpeg"
        return base64.b64decode(data), mimetype
    response = await client.get(url)
    response.raise_for_status()
    return response.content, response.headers.get("content-type", "image/jpeg").split(";")[0]


def check_model(url: str, headers: Dict[str, str], model: str) -> None:
    """Fail at startup if the key or model can't be used."""
    import httpx

    body = {"contents": [{"role": "user", "parts": [{"text": "ping"}]}], "generationConfig": {"maxOutputTokens": 1}}
    try:
        response = httpx.post(url, headers=headers, json=body, timeout=30)
    except httpx.HTTPError as exc:
        logger.warning("Startup check for %s failed: %s", model, exc)
        return
    if response.status_code in (400, 401, 403, 404) and is_account_error(response):
        raise SystemExit(f"Gemini can't be used with {model}: {error_message(response)}")


def is_account_error(response: Any) -> bool:
    message = error_message(response)
    return response.status_code in (401, 403, 404) or "API_KEY_INVALID" in response.text or "not found" in message.lower()


def error_message(response: Any) -> str:
    try:
        return str(response.json().get("error", {}).get("message") or response.text)
    except Exception:  # noqa: BLE001
        return response.text[:300]


async def post_with_retries(client: Any, url: str, body: Dict[str, Any], model: str, attempts: int = 5) -> str:
    import httpx

    delay = 2.0
    for attempt in range(attempts):
        try:
            response = await client.post(url, json=body)
        except httpx.HTTPError as exc:
            error: Optional[str] = f"{type(exc).__name__}: {exc}"
        else:
            if response.status_code == 200:
                return response_text(response.json())
            if response.status_code in (400, 401, 403, 404) and is_account_error(response):
                raise GeminiAccountError(f"Gemini can't be used with {model}: {error_message(response)}")
            if response.status_code not in (429, 500, 502, 503, 504):
                raise GeminiError(f"HTTP {response.status_code}: {error_message(response)}")
            error = f"HTTP {response.status_code}: {error_message(response)}"
        if attempt < attempts - 1:
            wait = delay * (1 + random.random())
            logger.warning("%s, retrying in %.0f seconds", error, wait)
            await asyncio.sleep(wait)
            delay *= 2
    raise GeminiError(f"Gave up after {attempts} attempts: {error}")


def response_text(data: Dict[str, Any]) -> str:
    blocked = (data.get("promptFeedback") or {}).get("blockReason")
    if blocked:
        raise GeminiError(f"Gemini blocked the prompt: {blocked}")
    candidate = (data.get("candidates") or [{}])[0]
    parts = (candidate.get("content") or {}).get("parts") or []
    text = "".join(part.get("text", "") for part in parts if not part.get("thought"))
    if not text:
        raise GeminiError(f"Gemini returned no answer ({candidate.get('finishReason', 'no reason')})")
    return text


def stop_on_account_error(annotate: Annotator) -> Annotator:
    async def wrapped(task: dict, config: dict) -> dict:
        try:
            return await annotate(task, config)  # type: ignore[misc]
        except GeminiAccountError as exc:
            raise SystemExit(str(exc)) from None

    return wrapped
