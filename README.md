# News Writing Style Over Time

## Project goal

Analyze how the writing style of political and current-events news articles has
changed over roughly 30 years. The initial target is about 100 articles per
year, for a corpus of approximately 3,000 articles.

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

## Status

Project setup is in progress. The collection and analysis pipeline have not yet
been implemented.
