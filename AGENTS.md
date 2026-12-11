# Ellf Templates

Each top-level directory is one Ellf project template, in the format the `ellf-template` skill exports and imports: a `README.md` that documents every resource, plus `plans/`, `recipes/`, `config/` and `assets/` as needed. Templates are written by exporting a project with `/ellf-template`; edit their wording by hand, but keep the directory structure and file names.

[`templates.json`](templates.json) is the source of truth for the list of templates. The list of templates in the [README](README.md) is made from it.

## Adding or updating a template

When a template directory is added, or its README changes what the template includes, update both places.

### 1. `templates.json`

A JSON list with one object per template, in the same order as the README, with new templates added at the end. Read the template's README to fill in the fields:

| Field | Value |
| --- | --- |
| `name` | The directory name, e.g. `helpdesk-routing`. |
| `title` | Title Case, from the README's `# Ellf Template: <title>` heading. |
| `description` | Two or three sentences: what the project does, then what the workflow covers. Plain text, no markdown. |
| `tags` | Tags for the directory filters on the website, unique and Title Case where it applies. First the use cases: `Getting Started` (for simple templates to start with, listed first), `Information Extraction`, `Named Entity Recognition`, `Relation Extraction`, `Text Classification`, `PDFs`, `Images`, `Audio & Video`, `Linguistic Annotation`, `LLM Distillation`, `Automatic Annotation` (models or LLMs produce annotations for the dataset), `Synthetic Data` (the workflow is about creating synthetic data, not just using some), `Evaluation`, `Model Training`, `Data Import & Export`. Then the tools, libraries and services the template's workflows use, by product name, from the recipes and custom recipe code it uses: `spaCy`, `Hugging Face`, `Google`, `Gemini`, `OpenAI`, `Anthropic`, `Claude`, `Ollama`, `Gemma`, `Qwen`, `gpt-oss`, `Mistral`, `Jev`, `Streamlit`, `marimo`, `Docling`, `Tesseract`, `Neo4j`, `MCP`, `Amazon S3`, `Google Cloud Storage`. For a Google product, also add `Google` before it, so people can filter by everything from Google. Name the tool, not the provider you get a key from: `Gemini` here, `Google AI` under `api_keys`. Don't tag tools that only appear in the sample data. The directory counts every tag that isn't one of its use cases as an integration, so reuse these values where they fit, and add a new use case to the directory's `use_cases` before using it. |
| `counts` | `tasks`, `actions`, `agents`, `services`: the number of sections under the README's Tasks, Actions, Agents and Services headings. `recipes`: the custom recipes in `recipes/`, i.e. the functions decorated with a recipe decorator such as `@task_recipe` or `@action_recipe`, not the number of packages (built-in recipes don't count). `plans`: the files in `plans/`. Include every key, with `0` where there are none. |
| `url` | `https://github.com/explosion/ellf-templates/tree/main/<name>` |
| `author` | Who made it, e.g. `Explosion`. Leave it out if unknown. |
| `gpu` | `true` if a job in the template can run on a GPU worker, e.g. transformer training with `--worker-class gpu`. Leave it out otherwise. |
| `sample_data` | `true` if `assets/input/` holds data to try the workflow with, otherwise `false`. |
| `api_keys` | The external services the template needs API keys for, by provider name (e.g. `Google AI`, `TypeSafe`), from the secrets under "What you need to provide". Leave it out if there are none. |
| `link` | A related article or video, shown on the template's page in the directory and in the README list: `title`, a one-sentence `description`, a `tag` such as `Blog Post` or `Case Study` (or an `icon` such as `youtube` for a video), and the `url`. Leave it out if there is none. |

Format with 2-space indentation and a trailing newline.

### 2. The README list

Add or update the template's entry under "## Templates", in the same order as `templates.json`:

```markdown
### [<title>](<name>)

<description>

**Tags:** Text Classification, Evaluation, Jev, Google, Gemini

**Link:** [<link title>](<link url>) &middot; <link description>

| Tasks | Actions | Agents | Plans | Sample data | API keys |
| :---: | :---: | :---: | :---: | :---: | --- |
| 9 | 3 | 1 | 4 | ✓ | Google AI, TypeSafe |
```

- **Tags:** `tags`, comma-separated, as plain text.
- **Link:** only if the template has a `link`: its `title` as the link text, its `url`, then `&middot;` and its `description`. Leave the line out otherwise.
- The table has a column for each non-zero count, in the order Tasks, Actions, Agents, Services, Custom recipes (`recipes`), Plans.
- Then GPU, with ✓ if `gpu` is true, Sample data, with ✓ if `sample_data` is true, and API keys, with `api_keys` comma-separated. Leave any of these columns out if it would be empty.

## Checks

- `python -m json.tool templates.json` passes, and every `name` has a directory with a `README.md`.
- `tags` only uses the values listed above, unless the template really needs a new one. Then also add it to the directory (`content/directory.json` on the website), under `use_cases` or `integrations`.
- The README has one entry per template, in the same order, matching `templates.json`.
- Every link in the README resolves.
