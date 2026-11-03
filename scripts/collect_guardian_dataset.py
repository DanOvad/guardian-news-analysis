import argparse
import json
import os
import random
import sys
from datetime import date
from pathlib import Path

if __package__:
    from .clean_guardian_year import clean_year
    from .collect_guardian_weekly import (
        MAX_ATTEMPTS_PER_ARTICLE,
        STRATA_PER_YEAR,
        collect_week,
        load_or_create_plan,
        read_week_checkpoint,
    )
    from .export_guardian_dataset import export_dataset
    from .guardian_api import (
        DailyRequestBudget,
        GuardianClient,
        RequestBudgetExceeded,
    )
else:
    from clean_guardian_year import clean_year
    from collect_guardian_weekly import (
        MAX_ATTEMPTS_PER_ARTICLE,
        STRATA_PER_YEAR,
        collect_week,
        load_or_create_plan,
        read_week_checkpoint,
    )
    from export_guardian_dataset import export_dataset
    from guardian_api import DailyRequestBudget, GuardianClient, RequestBudgetExceeded


DEFAULT_DAILY_REQUEST_LIMIT = 400


def year_checkpoint_paths(year: int, directory: Path) -> list[Path]:
    return sorted(directory.glob(f"{year}-week-??.json"))


def is_year_complete(year: int, directory: Path) -> bool:
    checkpoint_paths = year_checkpoint_paths(year, directory)
    if len(checkpoint_paths) != STRATA_PER_YEAR:
        return False
    weeks = set()
    for path in checkpoint_paths:
        try:
            checkpoint = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return False
        if (
            not isinstance(checkpoint, dict)
            or checkpoint.get("year") != year
            or checkpoint.get("week") not in range(1, STRATA_PER_YEAR + 1)
            or not isinstance(checkpoint.get("articles"), list)
            or checkpoint.get("saved_count") != len(checkpoint["articles"])
        ):
            return False
        weeks.add(checkpoint["week"])
    return weeks == set(range(1, STRATA_PER_YEAR + 1))


def week_request_bound(checkpoint: dict | None, quota: int) -> int:
    if checkpoint is None:
        return 1 + quota * MAX_ATTEMPTS_PER_ARTICLE
    saved = checkpoint["saved_count"]
    if saved >= quota:
        return 0
    attempted_ranks = {
        attempt.get("rank")
        for attempt in checkpoint.get("attempts", [])
        if isinstance(attempt, dict)
    }
    return min(
        max(0, checkpoint["total_matches"] - len(attempted_ranks)),
        (quota - saved) * MAX_ATTEMPTS_PER_ARTICLE,
    )


def collect_year(
    year: int,
    target: int,
    seed: int | None,
    raw_root: Path,
    client: GuardianClient,
) -> tuple[bool, int, int]:
    output_directory = raw_root / str(year)
    output_directory.mkdir(parents=True, exist_ok=True)
    resolved_seed, strata = load_or_create_plan(output_directory, year, target, seed)
    print(f"Year {year}: target={target}, seed={resolved_seed}.")

    seen_ids: set[str] = set()
    total_saved = 0
    total_shortfall = 0
    for week in range(1, STRATA_PER_YEAR + 1):
        stratum = strata[week]
        checkpoint_path = output_directory / f"{year}-week-{week:02d}.json"
        existing_checkpoint = None
        if checkpoint_path.exists():
            existing_checkpoint = read_week_checkpoint(checkpoint_path, year, stratum)
            for article in existing_checkpoint["articles"]:
                article_id = article.get("id")
                if article_id:
                    if article_id in seen_ids:
                        raise RuntimeError(f"Duplicate article ID in {year} checkpoints: {article_id}")
                    seen_ids.add(article_id)

        if existing_checkpoint and existing_checkpoint["shortfall"] == 0:
            total_saved += existing_checkpoint["saved_count"]
            continue

        request_bound = week_request_bound(existing_checkpoint, stratum["quota"])
        if client.request_budget.remaining < request_bound:
            print(
                f"Pausing before {year} week {week:02d}: need up to {request_bound} "
                f"requests to safely complete this checkpoint, "
                f"{client.request_budget.remaining} remain in today's tracked budget."
            )
            total_saved += existing_checkpoint["saved_count"] if existing_checkpoint else 0
            return False, total_saved, total_shortfall

        checkpoint = collect_week(
            client=client,
            year=year,
            stratum=stratum,
            rng=random.Random(
                f"{resolved_seed}:{week}:retry:"
                f"{len(existing_checkpoint['attempts']) if existing_checkpoint else 0}"
            ),
            seed=resolved_seed,
            output_path=checkpoint_path,
            existing_ids=seen_ids,
            prior_checkpoint=existing_checkpoint,
        )
        for article in checkpoint["articles"]:
            article_id = article.get("id")
            if article_id:
                if article_id in seen_ids:
                    raise RuntimeError(f"Duplicate article ID in {year} checkpoints: {article_id}")
                seen_ids.add(article_id)
        total_saved += checkpoint["saved_count"]
        total_shortfall += checkpoint["shortfall"]
        print(
            f"  week {week:02d}: {checkpoint['total_matches']} matches, "
            f"{checkpoint['candidate_ranks_attempted']} rank attempts, "
            f"{checkpoint['saved_count']}/{stratum['quota']} saved."
        )

    return True, total_saved, total_shortfall


def completed_years(start_year: int, end_year: int, cleaned_root: Path) -> list[int]:
    years = []
    for year in range(start_year, end_year + 1):
        if is_year_complete(year, cleaned_root / str(year)):
            years.append(year)
    return years


def main() -> int:
    last_complete_year = date.today().year - 1
    parser = argparse.ArgumentParser(
        description=(
            "Collect the Guardian Politics dataset one resumable, quota-bounded "
            "batch at a time; clean completed years and refresh analysis CSVs."
        )
    )
    parser.add_argument("--start-year", type=int, default=2000)
    parser.add_argument("--end-year", type=int, default=last_complete_year)
    parser.add_argument("--target", type=int, default=100)
    parser.add_argument(
        "--daily-request-limit",
        type=int,
        default=DEFAULT_DAILY_REQUEST_LIMIT,
        help=f"Maximum requests this script records per UTC day (default: {DEFAULT_DAILY_REQUEST_LIMIT}).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        help="Optional base seed; each year uses base seed plus its offset from --start-year.",
    )
    parser.add_argument(
        "--raw-root",
        type=Path,
        default=Path("data") / "guardian-weekly",
    )
    parser.add_argument(
        "--clean-root",
        type=Path,
        default=Path("data") / "guardian-weekly-cleaned",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data") / "guardian-analysis",
    )
    args = parser.parse_args()

    if args.start_year < 2000 or args.end_year < args.start_year:
        parser.error("--start-year must be 2000 or later and --end-year must not precede it.")
    if args.end_year > last_complete_year:
        parser.error(f"--end-year must be {last_complete_year} or earlier.")
    if not 1 <= args.target <= 100:
        parser.error("--target must be between 1 and 100.")
    if not 1 <= args.daily_request_limit <= 450:
        parser.error("--daily-request-limit must be between 1 and 450.")

    api_key = os.environ.get("GUARDIAN_API_KEY")
    if not api_key:
        print("GUARDIAN_API_KEY is not set in this terminal.", file=sys.stderr)
        return 1

    budget_path = Path("data") / "guardian-weekly" / ".request-budget.json"
    try:
        budget = DailyRequestBudget(budget_path, args.daily_request_limit)
        client = GuardianClient(api_key, request_budget=budget)
        raw_root = args.raw_root
        clean_root = args.clean_root
        output_directory = args.output
        raw_root.mkdir(parents=True, exist_ok=True)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Could not initialize collection: {error}", file=sys.stderr)
        return 1

    print(
        f"Collection range: {args.start_year}-{args.end_year}; target={args.target}/year; "
        f"UTC request budget={budget.used}/{budget.limit} used."
    )

    paused = False
    try:
        for year in range(args.start_year, args.end_year + 1):
            seed = args.seed + (year - args.start_year) if args.seed is not None else None
            complete, saved, shortfall = collect_year(
                year,
                args.target,
                seed,
                raw_root,
                client,
            )
            if complete:
                clean_year(year, raw_root / str(year), clean_root / str(year))
                print(
                    f"Year {year} complete: {saved} articles; "
                    f"unfilled weekly slots={shortfall}."
                )
            else:
                paused = True
                break
    except RequestBudgetExceeded:
        paused = True
        print(
            f"Daily request budget reached ({budget.used}/{budget.limit}); "
            "the current week was not started without enough budget to checkpoint it."
        )
    except (OSError, RuntimeError) as error:
        print(f"Dataset collection stopped: {error}", file=sys.stderr)
        print("Saved checkpoints remain available to resume.", file=sys.stderr)
        return 1

    years_ready = completed_years(args.start_year, args.end_year, clean_root)
    if years_ready:
        try:
            article_count, stratum_count, shortfall_count = export_dataset(
                years_ready,
                clean_root,
                output_directory,
            )
        except (OSError, RuntimeError) as error:
            print(f"Collection finished, but dataset export failed: {error}", file=sys.stderr)
            return 1
        print(
            f"Analysis tables refreshed for {len(years_ready)} complete years "
            f"({years_ready[0]}-{years_ready[-1]}): {article_count} articles, "
            f"{stratum_count} weekly strata, {shortfall_count} unfilled slots."
        )
    else:
        print("No complete cleaned years are available to export yet.")

    print(
        f"Tracked API requests today: {budget.used}/{budget.limit}. "
        "The counter is stored locally for this UTC date."
    )
    if paused or years_ready and years_ready[-1] < args.end_year:
        print("Rerun the same command after the daily request budget resets to resume.")
    elif years_ready and years_ready[-1] == args.end_year:
        print("The requested dataset range is complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
