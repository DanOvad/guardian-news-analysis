import argparse
import csv
import json
import sys
from pathlib import Path


ARTICLE_COLUMNS = [
    "source",
    "section",
    "sampling_algorithm",
    "year",
    "week",
    "stratum_from_date",
    "stratum_to_date",
    "article_id",
    "publication_date",
    "headline",
    "url",
    "byline",
    "word_count",
    "stratum_total_matches",
    "stratum_sample_count",
    "stratum_target",
    "stratum_shortfall",
    "sampling_seed",
    "cleaner_version",
    "body_text_char_count",
    "body_text",
]
STRATUM_COLUMNS = [
    "source",
    "section",
    "sampling_algorithm",
    "year",
    "week",
    "from_date",
    "to_date",
    "total_matches",
    "sample_count",
    "target",
    "shortfall",
    "sampling_seed",
    "cleaner_version",
]
EXPECTED_WEEKS = set(range(1, 53))
SUPPORTED_ALGORITHMS = {
    "weekly-random-rank-v1",
    "weekly-random-page-v1",
}


def read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError(f"Could not read valid UTF-8 JSON: {path}") from None
    if not isinstance(value, dict):
        raise RuntimeError(f"Expected a JSON object in {path}")
    return value


def load_year(
    year: int, input_directory: Path, article_ids: set[str]
) -> tuple[list[dict], list[dict]]:
    year_directory = input_directory / str(year)
    if not year_directory.is_dir():
        raise RuntimeError(f"Cleaned checkpoints not found: {year_directory}")

    checkpoint_paths = sorted(year_directory.glob(f"{year}-week-??.json"))
    checkpoints = [read_json(path) for path in checkpoint_paths]
    weeks = [checkpoint.get("week") for checkpoint in checkpoints]
    if len(weeks) != 52 or set(weeks) != EXPECTED_WEEKS:
        raise RuntimeError(
            f"{year} must have exactly one cleaned checkpoint for each of 52 weeks; "
            f"found {len(weeks)}."
        )

    article_rows = []
    stratum_rows = []
    for path, checkpoint in zip(checkpoint_paths, checkpoints):
        week = checkpoint.get("week")
        if (
            checkpoint.get("year") != year
            or checkpoint.get("algorithm") not in SUPPORTED_ALGORITHMS
            or checkpoint.get("cleaner_version") is None
            or not isinstance(checkpoint.get("articles"), list)
        ):
            raise RuntimeError(f"Invalid cleaned checkpoint metadata: {path}")

        articles = checkpoint["articles"]
        sample_count = checkpoint.get("saved_count")
        total_matches = checkpoint.get("total_matches")
        target = checkpoint.get("weekly_target")
        shortfall = checkpoint.get("shortfall")
        seed = checkpoint.get("sampling_seed")
        if (
            not isinstance(sample_count, int)
            or sample_count != len(articles)
            or not isinstance(total_matches, int)
            or total_matches < 0
            or not isinstance(target, int)
            or target < 0
            or not isinstance(shortfall, int)
            or shortfall != max(0, target - sample_count)
            or not isinstance(seed, int)
        ):
            raise RuntimeError(f"Invalid sample counts or plan metadata: {path}")

        base = {
            "source": checkpoint.get("source", ""),
            "section": checkpoint.get("section", ""),
            "sampling_algorithm": checkpoint["algorithm"],
            "year": year,
            "week": week,
            "from_date": checkpoint.get("from_date", ""),
            "to_date": checkpoint.get("to_date", ""),
            "total_matches": total_matches,
            "sample_count": sample_count,
            "target": target,
            "shortfall": shortfall,
            "sampling_seed": seed,
            "cleaner_version": checkpoint["cleaner_version"],
        }
        stratum_rows.append(base)

        for article in articles:
            if not isinstance(article, dict):
                raise RuntimeError(f"Invalid article record in {path}")
            article_id = article.get("id")
            body_text = article.get("body_text")
            if not isinstance(article_id, str) or not article_id:
                raise RuntimeError(f"Article without an ID in {path}")
            if article_id in article_ids:
                raise RuntimeError(f"Duplicate article ID found: {article_id}")
            if not isinstance(body_text, str) or not body_text.strip():
                raise RuntimeError(f"Article {article_id} has no cleaned body text in {path}")
            if "body" in article:
                raise RuntimeError(f"Cleaned article {article_id} unexpectedly contains raw HTML")

            word_count = article.get("word_count")
            if word_count not in (None, ""):
                try:
                    word_count = int(word_count)
                except (TypeError, ValueError):
                    raise RuntimeError(f"Invalid word count for article {article_id}") from None
            else:
                word_count = ""

            article_ids.add(article_id)
            article_rows.append(
                {
                    "source": base["source"],
                    "section": base["section"],
                    "sampling_algorithm": base["sampling_algorithm"],
                    "year": year,
                    "week": week,
                    "stratum_from_date": base["from_date"],
                    "stratum_to_date": base["to_date"],
                    "article_id": article_id,
                    "publication_date": article.get("publication_date", ""),
                    "headline": article.get("headline", ""),
                    "url": article.get("url", ""),
                    "byline": article.get("byline", ""),
                    "word_count": word_count,
                    "stratum_total_matches": total_matches,
                    "stratum_sample_count": sample_count,
                    "stratum_target": target,
                    "stratum_shortfall": shortfall,
                    "sampling_seed": seed,
                    "cleaner_version": checkpoint["cleaner_version"],
                    "body_text_char_count": len(body_text),
                    "body_text": body_text,
                }
            )

    return article_rows, stratum_rows


def write_csv(path: Path, columns: list[str], rows: list[dict]) -> None:
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    try:
        with temporary_path.open("w", encoding="utf-8-sig", newline="") as output_file:
            writer = csv.DictWriter(
                output_file,
                fieldnames=columns,
                extrasaction="raise",
                lineterminator="\n",
            )
            writer.writeheader()
            writer.writerows(rows)
        temporary_path.replace(path)
    except OSError as error:
        raise RuntimeError(f"Could not write CSV {path}: {error}") from None


def export_dataset(
    years: list[int],
    input_directory: Path,
    output_directory: Path,
) -> tuple[int, int, int]:
    input_directory = input_directory.resolve()
    output_directory = output_directory.resolve()
    for year in years:
        year_input = (input_directory / str(year)).resolve()
        if (
            year_input == output_directory
            or year_input in output_directory.parents
            or output_directory in year_input.parents
        ):
            raise RuntimeError("Output directory must not overlap a cleaned input directory.")

    article_ids: set[str] = set()
    article_rows = []
    stratum_rows = []
    for year in years:
        year_articles, year_strata = load_year(year, input_directory, article_ids)
        article_rows.extend(year_articles)
        stratum_rows.extend(year_strata)

    output_directory.mkdir(parents=True, exist_ok=True)
    write_csv(output_directory / "articles.csv", ARTICLE_COLUMNS, article_rows)
    write_csv(output_directory / "weekly_strata.csv", STRATUM_COLUMNS, stratum_rows)
    return len(article_rows), len(stratum_rows), sum(
        row["shortfall"] for row in stratum_rows
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Export cleaned weekly Guardian checkpoints into analysis-ready CSV tables."
    )
    parser.add_argument(
        "--years",
        type=int,
        nargs="+",
        required=True,
        help="One or more years with complete cleaned weekly checkpoints.",
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("data") / "guardian" / "weekly" / "cleaned",
        help="Directory containing cleaned year folders.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data") / "guardian" / "analysis",
        help="Directory for the combined CSV tables.",
    )
    args = parser.parse_args()
    if len(set(args.years)) != len(args.years):
        parser.error("--years must not contain duplicates.")
    if any(year < 2000 for year in args.years):
        parser.error("All years must be 2000 or later.")

    try:
        articles, strata, shortfalls = export_dataset(
            args.years,
            args.input,
            args.output,
        )
    except (OSError, RuntimeError) as error:
        print(error, file=sys.stderr)
        return 1

    output_directory = args.output.resolve()
    print(f"Exported {articles} articles and {strata} weekly strata.")
    print(f"Article table: {output_directory / 'articles.csv'}")
    print(f"Strata table: {output_directory / 'weekly_strata.csv'}")
    if shortfalls:
        print(f"Warning: {shortfalls} weekly target slots were unfilled.")
    print("Both CSV files are local data and ignored by Git.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
