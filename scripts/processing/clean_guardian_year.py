import argparse
import json
import sys
from pathlib import Path

if __package__:
    from .clean_guardian_html import CLEANER_VERSION, clean_guardian_html
    from ..collection.guardian_api import write_checkpoint
else:
    from clean_guardian_html import CLEANER_VERSION, clean_guardian_html
    from scripts.collection.guardian_api import write_checkpoint


def clean_year(year: int, input_directory: Path, output_directory: Path) -> tuple[int, int]:
    input_directory = input_directory.resolve()
    output_directory = output_directory.resolve()
    if (
        input_directory == output_directory
        or input_directory in output_directory.parents
        or output_directory in input_directory.parents
    ):
        raise RuntimeError("Input and output directories must not overlap.")
    if not input_directory.is_dir():
        raise RuntimeError(f"Input directory does not exist: {input_directory}")

    checkpoint_paths = sorted(input_directory.glob(f"{year}-week-??.json"))
    if not checkpoint_paths:
        raise RuntimeError(f"No weekly checkpoints found in {input_directory}")
    output_directory.mkdir(parents=True, exist_ok=True)

    total_articles = 0
    for checkpoint_path in checkpoint_paths:
        try:
            checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            raise RuntimeError(f"Could not read checkpoint: {checkpoint_path}") from None
        if (
            not isinstance(checkpoint, dict)
            or checkpoint.get("year") != year
            or not isinstance(checkpoint.get("articles"), list)
        ):
            raise RuntimeError(f"Checkpoint has invalid metadata or articles: {checkpoint_path}")

        cleaned_checkpoint = {
            key: value for key, value in checkpoint.items() if key != "articles"
        }
        cleaned_checkpoint["cleaner_version"] = CLEANER_VERSION
        cleaned_articles = []
        for article in checkpoint["articles"]:
            if not isinstance(article, dict) or not isinstance(article.get("body"), str):
                raise RuntimeError(f"Article without an HTML body in {checkpoint_path}")
            try:
                body_text = clean_guardian_html(article["body"])
            except (TypeError, ValueError) as error:
                article_id = article.get("id", "unknown")
                raise RuntimeError(
                    f"Could not clean article {article_id} in {checkpoint_path}: {error}"
                ) from None
            cleaned_article = {key: value for key, value in article.items() if key != "body"}
            cleaned_article["body_html_char_count"] = len(article["body"])
            cleaned_article["body_text_char_count"] = len(body_text)
            cleaned_article["body_text"] = body_text
            cleaned_articles.append(cleaned_article)
        cleaned_checkpoint["articles"] = cleaned_articles

        output_path = output_directory / checkpoint_path.name
        write_checkpoint(output_path, cleaned_checkpoint)
        saved = len(cleaned_articles)
        total_articles += saved
        print(f"{checkpoint_path.name}: cleaned {saved} articles -> {output_path}")

    plan_path = input_directory / "sampling-plan.json"
    if plan_path.exists():
        try:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            raise RuntimeError(f"Could not read sampling plan: {plan_path}") from None
        write_checkpoint(output_directory / plan_path.name, plan)

    return len(checkpoint_paths), total_articles


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Convert weekly Guardian checkpoint article HTML to plain text."
    )
    parser.add_argument("--year", type=int, required=True, help="Collection year.")
    parser.add_argument(
        "--input",
        type=Path,
        help=(
            "Raw weekly checkpoint directory "
            "(default: data/guardian/weekly/raw/<year>)."
        ),
    )
    parser.add_argument(
        "--output",
        type=Path,
        help=(
            "Cleaned output directory "
            "(default: data/guardian/weekly/cleaned/<year>)."
        ),
    )
    args = parser.parse_args()
    input_directory = (
        args.input
        or Path("data") / "guardian" / "weekly" / "raw" / str(args.year)
    )
    output_directory = (
        args.output
        or Path("data") / "guardian" / "weekly" / "cleaned" / str(args.year)
    )

    try:
        checkpoints, articles = clean_year(
            args.year,
            input_directory,
            output_directory,
        )
    except (OSError, RuntimeError) as error:
        print(error, file=sys.stderr)
        return 1

    print(
        f"Cleaned {articles} articles across {checkpoints} weekly checkpoints "
        f"into {output_directory}."
    )
    print("Raw HTML checkpoints were left unchanged; both directories are Git-ignored.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
