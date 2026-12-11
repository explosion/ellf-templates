<a href="https://explosion.ai"><img src="https://explosion.ai/assets/img/logo.svg" width="125" height="125" align="right" alt="Explosion" /></a>

# Ellf Templates

This repository contains a collection of project templates for [Ellf](https://ellf.ai), our new tool platform for agentic NLP development. Templates make it easy to get started by setting up end-to-end workflows and adapt them for different use cases. For more details, see the [templates documentation](https://ellf.ai/docs/templates).

> ✨ **Try Ellf:** Read more and sign up for a free trial [here](https://ellf.ai)!

To use a template, run the [`ellf-template`](https://ellf.ai/docs/modules#templates) skill in your coding assistant like Claude Code and point it to the URL or a local directory of the template you want to use. Ellf will then take care of the rest and set up everything you need to run the project:

```bash
# Your coding agent, e.g. Claude Code
/ellf-template Set up this project: https://github.com/explosion/ellf-templates/tree/main/helpdesk-routing
```

The template documents what's needed to adapt it to your custom use case and data, and your coding agent will ask any required follow-up questions and ask you for confirmation before creating anything. If you prefer doing it manually, you can run the CLI commands included with the template. Once all resources are created in the platform, the agent will make a final pass over the project plans, update the `@@` placeholders with the correct links and update the plans to reflect any modifications you made.

You can also use `ellf-template` to [export](https://ellf.ai/docs/templates#create) any existing Ellf project to a reusable template to share your workflows with others or adapt them for different use cases. To contribute a template you've built, [get in touch](mailto:contact@explosion.ai?subject=Ellf%20Templates).

## Templates

### [Replacing an LLM Classifier with Jev](llm-to-jev)

Evaluate moving an LLM-based classifier to Jev, which answers with calibrated probabilities instead of text, and carry the move out. Compares Jev with the LLM on past records, has a person annotate a blind sample of disagreements and random records in about an hour, uses the annotations to add rules and choose per-label thresholds, and exports a configuration to run Jev in production, with optional checks for drift.

**Tags:** Text Classification, Evaluation, Jev

**Link:** [How Popp is saving 76% in token costs with Ellf and Jev](https://explosion.ai/blog/popp-llms-jev) &middot; Using this template, Popp made their NLP pipelines more accurate, faster and cheaper

| Tasks | Actions | Plans | API keys |
| :---: | :---: | :---: | --- |
| 2 | 3 | 1 | TypeSafe |

### [Evaluating an LLM Classifier](llm-classifier-eval)

Measure a classifier that's built on an LLM prompt against people, without changing it. An action reads its logged decisions, sampling by label, or runs it over a random sample of texts, and saves its answers as one more annotator; people label the same texts blind after a short pilot, the built-in review settles every disagreement, and the annotation dashboard shows how often it agrees with the settled labels and which labels it confuses.

**Tags:** Evaluation, Text Classification, Streamlit

| Tasks | Actions | Services | Custom recipes | Plans | API keys |
| :---: | :---: | :---: | :---: | :---: | --- |
| 4 | 2 | 1 | 1 | 1 | Your LLM provider |

### [NER Data from a Panel of Open-Weight LLMs](create-ner-data)

Annotate texts with named entities using a panel of open-weight LLMs on your own cluster's GPU, with no per-token API costs. Three models served by Ollama annotate every text, correction rules fix the errors they make systematically, a Dawid-Skene consensus learns how far to trust each model, and a short yes/no review of the entities it's least sure of corrects it into a silver-standard dataset, with an optional corrected evaluation set.

**Tags:** Named Entity Recognition, LLM Distillation, Automatic Annotation, spaCy, Ollama, Google, Gemma, gpt-oss, Mistral

**Link:** [Quickly creating NER data with Vibe NLP](https://explosion.ai/blog/agent-consensus-ner) &middot; How to use this template to cheaply acquire high-quality NER data with open-weight models

| Tasks | Actions | Services | Plans | GPU |
| :---: | :---: | :---: | :---: | :---: |
| 2 | 11 | 1 | 1 | ✓ |

### [Finding NER Annotation Errors by Jackknifing](ner-jackknifing)

Find the errors in a large set of named entity annotations by checking every text against a model that never saw it. The annotations are split into folds, a model per fold trains on the others as parallel jobs and predicts the fold it didn't see, and a review shows only the texts where the prediction and the annotation disagree, round after round until the data is in good shape, before training the final model on the corrected annotations.

**Tags:** Named Entity Recognition, Evaluation, Model Training, spaCy

**Link:** [How Balo builds on-device PII anonymization with Ellf and Prodigy](https://explosion.ai/blog/balo-pii-anonymization) &middot; Using this template, Balo significantly improved their corpus and models for legal text

| Tasks | Actions | Services | Custom recipes | Plans |
| :---: | :---: | :---: | :---: | :---: |
| 1 | 14 | 1 | 1 | 1 |

### [Knowledge Graph from Documents](knowledge-graph)

Turn your documents into a knowledge graph of entities and relations, and measure how accurate it is. Entity mentions, links to your own entity list, and relations are labelled as separate steps by rules, models, LLMs or annotators, and each step is scored against gold labels from held-out documents, as is the final graph. The graph runs in Neo4j on your cluster, and every edge points back to the passages it came from.

**Tags:** Information Extraction, Named Entity Recognition, Relation Extraction, Automatic Annotation, Evaluation, spaCy, Neo4j

| Tasks | Actions | Agents | Services | Custom recipes | Plans |
| :---: | :---: | :---: | :---: | :---: | :---: |
| 5 | 8 | 2 | 1 | 10 | 1 |

### [Helpdesk Routing with Jev](helpdesk-routing)

Find out whether Jev is good enough to route IT support tickets to the right technician by problem area. Settles the label scheme in a pilot with a Gemini second opinion, builds a human-labelled evaluation set with an agreement check and a blind slip check, scores Jev against a bar agreed in advance, and sets up daily routing with a monthly problem-area report.

**Tags:** Text Classification, Evaluation, Jev, Google, Gemini

| Tasks | Actions | Agents | Plans | Sample data | API keys |
| :---: | :---: | :---: | :---: | :---: | --- |
| 9 | 3 | 1 | 4 | ✓ | Google AI, TypeSafe |

### [Support Ticket Insights](support-insights)

Extract products, features, error codes, versions and integrations from customer support tickets and route each ticket to the right queue. An LLM drafts the entity annotations, people curate them, a pretrained pipeline suggests the generic entity types, and the passes are adjudicated into a gold set that trains a custom spaCy NER pipeline and a separate routing classifier.

**Tags:** Information Extraction, Text Classification, LLM Distillation, Automatic Annotation, Evaluation, spaCy, Google, Gemini

**Link:** [Support Ticket Insights: Custom NLP with Claude Code and agents](https://www.youtube.com/watch?v=WvlUl5c9-zM&list=PLLU8Ghv6hhVA&index=2) &middot; How to turn an LLM prototype into a fast, cheap and fully private NLP component

| Tasks | Actions | Agents | Services | Plans | Sample data | API keys |
| :---: | :---: | :---: | :---: | :---: | :---: | --- |
| 8 | 6 | 1 | 2 | 4 | ✓ | Google AI |

### [GitHub Docs Issue Classifier](github-docs-issues)

Train a binary text classifier that predicts whether a GitHub issue is about documentation. Annotate a single label with accept or reject on the included GitHub issues or your own, then train a spaCy pipeline on the answers.

**Tags:** Getting Started, Text Classification, spaCy

| Tasks | Actions | Plans | Sample data |
| :---: | :---: | :---: | :---: |
| 1 | 1 | 1 | ✓ |

### [Food Ingredient Extraction](food-ingredients-ner)

Train a named entity recognizer that finds food ingredients in cooking comments from Reddit or your own texts. Highlight ingredients with match patterns as suggestions, train a quick first model on CPU and a more accurate transformer-based pipeline on GPU, and optionally correct the first model's suggestions in a second round and check the annotations in a dashboard.

**Tags:** Getting Started, Information Extraction, Named Entity Recognition, spaCy, Hugging Face

| Tasks | Actions | Services | Plans | GPU | Sample data |
| :---: | :---: | :---: | :---: | :---: | :---: |
| 2 | 2 | 1 | 1 | ✓ | ✓ |

### [Span Annotation with Paper and Highlighter Pens](paper-annotation)

Annotate named entities on paper with colored highlighter pens, one color per label. A script prints your texts with corner markers and QR codes, an action reads the highlights from photos or scans with computer vision and the printed layout, without OCR, and a Gemini agent and people review each text with its scan in Prodigy. Pages can also show suggestions to correct, such as a model's predictions: annotators cross out wrong ones with a pen and highlight what's missing.

**Tags:** Named Entity Recognition, Images, PDFs, Automatic Annotation, Google, Gemini, OpenCV

**Link:** [Creating NLP training data with highlighter pens](https://www.youtube.com/watch?v=81raLsPzcos&list=PLLU8Ghv6hhVA) &middot; Building a custom annotation tool for paper documents with Ellf and Claude Code

| Tasks | Actions | Agents | Custom recipes | Plans | Sample data | API keys |
| :---: | :---: | :---: | :---: | :---: | :---: | --- |
| 1 | 1 | 1 | 3 | 1 | ✓ | Google AI |

---

_The list is kept in sync with [`templates.json`](templates.json), the source of truth for template metadata._
