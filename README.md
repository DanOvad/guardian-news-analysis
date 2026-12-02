# News Writing Style Over Time

Analyze how Guardian Politics articles have changed over time. The project
uses a reproducible, 52-week stratified sample and stores raw checkpoints,
cleaned text, and analysis exports separately.

## Setup

Store the Guardian API key outside source control:

```powershell
$env:GUARDIAN_API_KEY = "your-key"
python -m pip install -r requirements.txt
python -m spacy download en_core_web_sm
```

Do not commit API keys, local data, or generated model files. `data/` and
`outputs/` are ignored by Git.

## Collection

Collection code lives in `scripts/collection/`:

- `collect_guardian_dataset.py` is the canonical full-range collector.
- `collect_guardian_weekly.py` provides shared 52-week strata and quotas.
- `guardian_api.py` provides the API client and request budget.
- `guardian_pilot.py` makes small exploratory API checks.

Run a pilot:

```powershell
python -m scripts.collection.guardian_pilot --year 2025 --limit 5
```

Collect 2000–2025 by default:

```powershell
python -m scripts.collection.collect_guardian_dataset --seed 2000
```

The collector checkpoints progress under `data/guardian-weekly-efficient/`.
Completed checkpoints are cleaned under
`data/guardian-weekly-efficient-cleaned/`, and CSV exports are refreshed under
`data/guardian-analysis-efficient/`.

The collector pauses at the configured daily API budget and can be rerun safely.
The free developer key's default tracked limit is 400 requests per UTC day.

## Cleaning and exporting

Processing code lives in `scripts/processing/`:

- `clean_guardian_html.py` converts article HTML to plain text.
- `clean_guardian_year.py` cleans one year of raw checkpoints.
- `export_guardian_dataset.py` creates article and weekly-strata CSV tables.

Clean and export a year range:

```powershell
python -m scripts.processing.clean_guardian_year --year 2000 `
  --input data\guardian-weekly-efficient\2000 `
  --output data\guardian-weekly-efficient-cleaned\2000
python -m scripts.processing.export_guardian_dataset --years 2000 2001 `
  --input data\guardian-weekly-efficient-cleaned `
  --output data\guardian-analysis-efficient
```

CSV is analysis-ready, but weekly JSON checkpoints remain the auditable source.
The efficient and legacy rank-based samples must not be mixed.

## Analysis

Open `notebooks/guardian_style_analysis.ipynb`. It prefers
`data/guardian-analysis-efficient/articles.csv` and, if present, the matching
weekly-strata table.

The notebook calculates transparent text and spaCy syntax measures, then uses
unsupervised clustering for exploration. Syntax clusters are not discourse
roles or epistemic labels. A supervised discourse model requires a written
codebook and manually labeled examples.

## Discourse baseline

Code for converting the external annotation corpus and training the baseline
is in `scripts/discourse/`.

Convert the downloaded archives:

```powershell
python -m scripts.discourse.import_discourse_dataset `
  --data-dir data\discourse-profiling `
  --output-dir data\discourse-profiling\csv
```

Train, evaluate, and predict:

```powershell
python -m scripts.discourse.discourse_profiling train `
  --input data\discourse-profiling\csv\train.csv `
  --model outputs\discourse-profiling-model.joblib

python -m scripts.discourse.discourse_profiling evaluate `
  --input data\discourse-profiling\csv\validation.csv `
  --model outputs\discourse-profiling-model.joblib

python -m scripts.discourse.discourse_profiling predict `
  --input data\guardian-analysis-efficient\articles.csv `
  --model outputs\discourse-profiling-model.joblib `
  --output outputs\discourse-predictions.csv
```

## Tests

Run:

```powershell
python -m unittest discover -s tests -v
```
