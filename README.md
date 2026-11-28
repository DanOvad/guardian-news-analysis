# News Writing Style Over Time

## Project goal

Analyze how the writing style of political and current-events news articles has
changed over time. The current collection scope starts in 2000, with a target
of about 100 articles per year. The initial 1996–1999 coverage checks showed
that the archive is sparse and inconsistent in those years, so they are
excluded from the planned collection.

The project will use Guardian articles as its initial source, accessed through
the Guardian Open Platform API. The focus is news coverage, not entertainment
or gossip.

## Initial research approach

- Collect articles across the study period, recording publication date,
  section, headline, and other available source metadata.
- Keep sampling and inclusion criteria as consistent as possible across years.
- Examine measurable style features such as sentence length, vocabulary,
  readability, punctuation, and parts of speech.
- Compare results over time while accounting for factors such as section and
  article length.
- Document sampling decisions, data limitations, and the methods used so the
  analysis can be reproduced.

The target sample and available historical coverage will be validated against
the API before the full collection is attempted.

## Data and API key

Do not commit API keys or downloaded article data. Store the Guardian API key in
the `GUARDIAN_API_KEY` environment variable when running project tools. Local
`.env` files, the `data/` directory, and the `outputs/` directory are ignored by
Git.

## API pilot

With `GUARDIAN_API_KEY` set in the VS Code terminal, run:

```powershell
python .\scripts\guardian_pilot.py --year 2025 --limit 5
```

The pilot makes one request for up to five Politics articles with full text and
saves the results as JSON Lines in `data/guardian-pilot-2025-01-01-to-2025-12-31.jsonl`.
The script limits requests to ten articles, does not overwrite an existing
sample, and never prints the API key. The `data/` directory is Git-ignored.
Check the Guardian API terms before using or sharing collected content.

To test a portion of a year, pass both date bounds. For example, to check the
first half of 1996:

```powershell
python .\scripts\guardian_pilot.py --year 1996 --from-date 1996-01-01 --to-date 1996-06-30 --limit 5
```

The script reports the total matching Politics articles for the date range and
saves up to five results to a date-range-specific file.

## Collecting a year

The weekly collector divides each year into 52 consecutive date ranges of
roughly one week each, then distributes the annual target as evenly as possible
across those ranges. For each selected article, it chooses a random result
position within the week's matching Politics articles, fetches the page
containing that position, and saves that article only if full text is
available. It retries other random positions when text is missing, up to three
attempts per requested article. Sampling positions without replacement avoids
reselecting the same result within a week; duplicate article IDs across weeks
are also rejected.

Each completed week is saved as a separate checkpoint under
`data/guardian-weekly/<year>/`. Rerunning skips completed weeks and retries
only shortfall weeks using previously untried result positions. The sampling
plan persists the seed and weekly quotas, so interrupted runs resume with the
same design. Checkpoints record date bounds, match counts, attempted ranks,
selected articles, and any remaining shortfall.

Start with the 2000 test year:

```powershell
python .\scripts\collect_guardian_weekly.py --year 2000 --target 100
```

For reproducible sampling, provide a seed:

```powershell
python .\scripts\collect_guardian_weekly.py --year 2000 --target 100 --seed 2000
```

The free developer key is limited to one request per second and 500 requests
per day; requests are throttled to stay below that rate. The target is capped
at 100 per run so the 52 count requests and bounded full-text retries fit
comfortably within the daily limit. Review the weekly checkpoints and
shortfalls before scaling to a decade. The old monthly collector and its 2000
pilot remain under `data/guardian/2000/` for comparison; do not combine that
monthly sample with the new weekly-stratified sample.

## Cleaning article HTML

Guardian checkpoint `body` values contain HTML. Keep the raw checkpoints
unchanged and generate a separate, Git-ignored plain-text dataset:

```powershell
python .\scripts\clean_guardian_year.py --year 2000
```

Cleaned checkpoints are written to `data/guardian-weekly-cleaned/2000/`. Each
article has a `body_text` field, with tags removed, entities decoded, paragraph
breaks retained, and script/style contents discarded. The output also records
the cleaner version and source/cleaned character counts; raw HTML is not copied
into the cleaned article records.

## Exporting analysis tables

After cleaning one or more years, combine their checkpoints into two local,
UTF-8 CSV files:

```powershell
python .\scripts\export_guardian_dataset.py --years 2000 2001
```

By default, the exporter writes:

- `data/guardian-analysis/articles.csv`: one row per article, including the
  `body_text` needed for text analysis.
- `data/guardian-analysis/weekly_strata.csv`: one row per sampled week,
  including match count, target, saved count, and shortfall.

Both tables are Git-ignored derived data; the weekly JSON checkpoints remain
the auditable source. CSV is convenient for Excel and pandas; pandas can load
the article table with `pandas.read_csv("data/guardian-analysis/articles.csv")`.
The exporter preserves multiline article text using normal CSV quoting.

The weekly match count is not necessarily the population of retrievable
full-text articles, so the exporter does not invent analysis weights. Keep the
strata table alongside analysis results; decide on weighting only after the
sampling frame and full-text availability are validated.

## Starting analysis in a notebook

Open `notebooks/guardian_style_analysis.ipynb` in VS Code or Jupyter and run
the cells from top to bottom. It prefers the efficient sample at
`data/guardian-analysis-efficient/`, falling back to
`data/guardian-analysis/` if the efficient article CSV is not present. It
checks article coverage and data quality, calculates starter measures such as
approximate sentence length, lexical diversity, and punctuation rates, and
summarizes them by year. It also creates a sentence-level table with
punctuation endings, length bands, quotation and pronoun tags,
and a rough subordination-marker count, then compares their article-level
shares over time. These sentence labels are heuristic and should be manually
validated before interpretation. It does not combine the two alternative
samples.

Install the notebook's Python dependencies and spaCy's English model in the
environment selected as the notebook kernel:

```powershell
python -m pip install -r requirements.txt
python -m spacy download en_core_web_sm
```

The notebook uses spaCy dependency parses to measure sentence length, part of
speech mix, clauses, passive constructions, and dependency-tree structure. It
then uses scikit-learn to cluster sentences by these syntactic features and
compare cluster proportions, positions, diversity, and transitions by year.
The clusters are unsupervised syntax groupings, **not** labels such as "main
event", "opinion", or "attributed claim." Those discourse and epistemic labels
need a written codebook and a manually labeled sample before a supervised
classifier can be trained or evaluated.

The notebook also retains simpler exploratory measures. Charts are displayed
if `matplotlib` is installed. First-pass automated features should be checked
against manually inspected sentences before drawing conclusions.

## Profiling news discourse by sentence

The project includes an independent TF-IDF/logistic-regression baseline
inspired by Choubey et al.'s [ACL 2020 paper](https://aclanthology.org/2020.acl-main.478/).
It uses the paper's released annotation labels but does not reproduce the
authors' source code or neural model. The corpus archives and generated CSVs
are kept locally under the Git-ignored `data/discourse-profiling/` directory.

The corpus converter reads each article's sentence IDs and annotations from
the `.txt` and `.ann` files and writes one CSV row per sentence. It preserves
the nine original discourse labels: `NA`, `Main`, `Main_Consequence`,
`Cause_Specific`, `Cause_General`, `Distant_Historical`,
`Distant_Anecdotal`, `Distant_Evaluation`, and
`Distant_Expectations_Consequences`. `Speech` is recorded separately as
`is_speech`; the baseline trains this as an additional binary classifier.

Convert the already downloaded train, validation, and test archives:

```powershell
python -m scripts.import_discourse_dataset `
  --data-dir data\discourse-profiling `
  --output-dir data\discourse-profiling\csv
```

Train only on the training split:

```powershell
python -m scripts.discourse_profiling train `
  --input data\discourse-profiling\csv\train.csv `
  --model outputs\discourse-profiling-model.joblib
```

Evaluate on validation while tuning, and reserve test evaluation for the final
check:

```powershell
python -m scripts.discourse_profiling evaluate `
  --input data\discourse-profiling\csv\validation.csv `
  --model outputs\discourse-profiling-model.joblib
```

To classify articles in the Guardian export, use its `article_id`, `headline`,
and `body_text` columns:

```powershell
python -m scripts.discourse_profiling predict `
  --input data\guardian-analysis\articles.csv `
  --model outputs\discourse-profiling-model.joblib `
  --output outputs\discourse-predictions.csv
```

The prediction CSV contains one row per sentence, with predicted discourse
label, confidence, and optional speech prediction. On the downloaded corpus,
the current baseline scored 0.47 accuracy and 0.42 macro F1 on the untouched
test split. These results are a baseline, not a reproduction of the paper's
reported neural-model performance. Use only model files you trust when
loading a saved model.

## Collecting the full dataset

The current full-dataset collector is maintained for backwards compatibility.
For future collection, the page-efficient version is recommended:

```powershell
python .\scripts\collect_guardian_dataset_efficient.py --seed 2000
```

It keeps the same 52 weekly strata and saves one randomly ordered list of
result pages per week. It requests up to 50 full-text results per page, then
randomly selects the needed article or articles from that response before
requesting another page. It checks that each candidate body produces readable
text before selecting it; pages containing only embeds or other non-text body
HTML are skipped. Existing checkpoints are revalidated on resume, and any
unreadable selected records are logged and replaced from untried pages where
possible. Completed page results are checkpointed, so it can resume after a
daily API limit without repeating pages. Its data is kept
separate under `data/guardian-weekly-efficient/` and
`data/guardian-weekly-efficient-cleaned/`; it refreshes CSVs in
`data/guardian-analysis-efficient/`. Checkpoints record
`weekly-random-page-v1`, distinct from the original rank-sampled data.

The efficient collector and the original full-dataset collector share the
tracked request counter at `data/guardian-weekly/.request-budget.json`. **Do not
run the two collectors at the same time.** Wait for the currently running
original collector to finish or stop cleanly before starting the efficient
version. The counter tracks those two scripts but cannot count manual API
calls or other tools.

The original resumable orchestrator works from 2000 through the last complete
calendar year by default. It uses random result ranks and remains available as
`collect_guardian_dataset.py`:

```powershell
python .\scripts\collect_guardian_dataset.py --seed 2000
```

By default, the original script tracks its API requests in
`data/guardian-weekly/.request-budget.json`, caps that tracked usage at 400 per
UTC date, and leaves 100 requests below the developer key's stated daily limit.
It pauses before a weekly checkpoint if the remaining tracked budget cannot
cover its conservative request bound. Rerun the same command after the budget
resets; completed checkpoints and saved sampling plans are reused. The counter
only tracks requests made by this orchestrator, not manual/API calls from other
tools, so avoid additional Guardian API requests on collection days. Reduce
`--daily-request-limit` if other calls are needed; do not increase it beyond the
free key's quota.

The script also accepts `--start-year`, `--end-year`, and `--target` to select a
smaller range. For example, `--start-year 2000 --end-year 2010 --seed 2000`
collects the first decade first. Check each run's summary and exported tables
before scaling further.

## Script guide

### Collecting articles

- `scripts/guardian_pilot.py` makes a small, one-request test pull for a year
  or date range. Use it to check Guardian coverage and full-text availability.
- `scripts/collect_guardian_year.py` is the earlier monthly-sampling collector.
  It distributes a year's target across 12 months and samples from result
  pages. It was an early trial, not the current full-dataset method.
- `scripts/collect_guardian_weekly.py` is the original weekly collector. It
  divides a year into 52 date ranges, distributes the target across them, and
  samples individual random result positions. If an article has no full text,
  it tries another position.
- `scripts/collect_guardian_dataset.py` is the original full-range
  orchestrator. It runs the original weekly collector across years, manages
  the daily request budget, cleans completed years, and refreshes the CSVs.
- `scripts/collect_guardian_dataset_efficient.py` is the recommended
  full-range collector. It uses the same weekly strata but fetches up to 50
  results per page and samples the needed articles from each response. It
  checkpoints progress so the same command can resume after the daily request
  budget is reached, then cleans and exports completed years.

### Cleaning and exporting

- `scripts/clean_guardian_html.py` provides the shared HTML-to-text cleaner.
  It removes markup and script/style content while preserving paragraph breaks.
- `scripts/clean_guardian_year.py` cleans one year's raw weekly JSON
  checkpoints into separate plain-text checkpoints. It leaves the raw files
  unchanged.
- `scripts/export_guardian_dataset.py` combines cleaned checkpoints into
  `articles.csv` and `weekly_strata.csv`. It checks checkpoint completeness and
  duplicate article IDs, and records the sampling algorithm in both tables.

### Shared API utilities

- `scripts/guardian_api.py` provides the shared Guardian API client,
  request throttling, daily request counter, article-record formatting, and
  checkpoint writing used by the collectors.

## Status

The API pilot, monthly and weekly collectors, HTML-to-text cleaner, analysis
table exporter, original full-dataset orchestrator, and page-efficient
orchestrator are implemented. The monthly 2000 collection is retained as a
pilot. Weekly rank-sampled and page-sampled datasets are stored separately and
marked with their sampling algorithms.
