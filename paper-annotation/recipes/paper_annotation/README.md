# Ellf Recipes - paper_annotation

Custom Ellf recipes for annotating on paper with highlighter pens:

- `paper_scans_read` (action, `recipes/read_scans.py`): reads the highlights in scans of pages printed with `scripts/generate_pdfs.py` and saves them as a `ner` dataset. The pages don't name colors: the label colors are given to the action and calibrated by the boxes filled in on the pages. For pages printed with suggestions (`--spans`), it also reads what was crossed out with a pen: suggestions (an X on the label or a line through the words), highlights (dropped) and whole texts (saved with the answer `ignore`, and left out of the review task), with the pen's color read from the "Cross out" box (or `--strike-color`). The computer vision is in `scan.py`, which has no Ellf dependencies and can run on its own: `python -m paper_annotation.scan <layout> <scans> --labels labels.json`.
- `paper_scans_review` (task, `recipes/review.py`): reviews the spans with the crop of the scan under the text, in the colors of the pens.
- `paper_scans_agent` (agent, `recipes/agent.py`): checks each text against its scan with a Gemini model.



## Python environment

Create and activate a virtual environment with Python 3.10 or above. Your
cluster runs recipes on Python 3.13, so using the same version locally avoids
surprises.

```console
$ python3 -m venv .venv
$ source .venv/bin/activate
$ python -m pip install --upgrade pip
$ python -m pip install ellf-recipes-sdk
```

Then run `ellf login` with the environment active. Besides signing you in, this
points the environment's `pip` at the private index that hosts Prodigy, so you
can install it later. If you use `uv` instead of `pip`, `ellf login` prints the
`UV_EXTRA_INDEX_URL` and `UV_KEYRING_PROVIDER` variables to set.

## Edit

The recipes live in `paper_annotation/recipes/`. Each recipe is a function decorated with one of
`task_recipe`, `action_recipe`, `agent_recipe` or `service_recipe` from
`ellf_recipes_sdk`.

To add a recipe, create a new module in `paper_annotation/recipes/`
and import it from `paper_annotation/recipes/__init__.py`. Only
imported modules are published, and the import order sets the order recipes
are shown in the app.

Import types such as `RecipeSettingsType` from `ellf_recipes_sdk`, not from
`prodigy`. Publishing imports your package locally to read the recipe
definitions, and it doesn't need Prodigy installed unless your modules import
it at the top level. Put any other `prodigy` imports inside the recipe
functions.

## Test locally (optional)

To run or test recipes on your machine you need Prodigy. After `ellf login`
has configured the environment, install it with the development requirements:

```console
$ python -m pip install -r requirements-dev.in
$ python -m pytest tests
```

## Publish

Publish the package to your cluster from the package directory:

```console
$ ellf publish code .
```

This builds the package, reads the recipe definitions from it and builds a
container image on your cluster. Dependencies listed in `requirements.in` are
installed into the image. The image already provides `ellf-recipes-sdk`,
Prodigy, spaCy and their dependencies at fixed versions, so list only the extra
packages your recipes need; a requirement that needs a different version of one
of those fails the publish. You can't publish the same version twice, so
increase `__version__` in `paper_annotation/about.py` before
publishing changes.

## Run

Once published, the recipes appear in the app and in the CLI:

```console
$ ellf actions create paper_scans_read --help
$ ellf tasks create paper_scans_review --help
$ ellf agents create paper_scans_agent --help
```

The template's README has the full commands.
