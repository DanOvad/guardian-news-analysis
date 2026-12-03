import argparse
import json
import os
import random
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

if __package__:
    from ..processing.clean_guardian_year import clean_year
    from ..processing.clean_guardian_html import clean_guardian_html
    from ..processing.export_guardian_dataset import export_dataset
    from .collect_guardian_weekly import STRATA_PER_YEAR, weekly_quotas, weekly_ranges
    from .guardian_api import (
        DailyRequestBudget,
        GuardianClient,
        RequestBudgetExceeded,
        article_record,
        write_checkpoint,
    )
else:
    from scripts.collection.collect_guardian_weekly import STRATA_PER_YEAR, weekly_quotas, weekly_ranges
    from scripts.collection.guardian_api import (
        DailyRequestBudget,
        GuardianClient,
        RequestBudgetExceeded,
        article_record,
        write_checkpoint,
    )
    from scripts.processing.clean_guardian_html import clean_guardian_html
    from scripts.processing.clean_guardian_year import clean_year
    from scripts.processing.export_guardian_dataset import export_dataset


ALGORITHM_VERSION = "weekly-random-page-v1"
PAGE_SIZE = 50
DEFAULT_DAILY_REQUEST_LIMIT = 400


def has_readable_text(article: dict) -> bool:
    body = article.get("body")
    if not isinstance(body, str):
        return False
    try:
        clean_guardian_html(body)
    except ValueError:
        return False
    return True


def load_or_create_plan(
    directory: Path,
    year: int,
    target: int,
    requested_seed: int | None,
) -> tuple[int, dict[int, dict]]:
    plan_path = directory / "sampling-plan.json"
    if plan_path.exists():
        try:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            raise RuntimeError(f"Could not read sampling plan: {plan_path}") from None
        if (
            not isinstance(plan, dict)
            or plan.get("algorithm") != ALGORITHM_VERSION
            or plan.get("year") != year
            or plan.get("target") != target
            or not isinstance(plan.get("seed"), int)
        ):
            raise RuntimeError(f"Existing plan does not match the efficient collector: {plan_path}")
        if requested_seed is not None and requested_seed != plan["seed"]:
            raise RuntimeError(
                f"Sampling plan uses seed {plan['seed']}; rerun without --seed "
                f"or with --seed {plan['seed']}."
            )
        quotas = plan.get("weekly_quotas")
        if not isinstance(quotas, dict):
            raise RuntimeError(f"Sampling plan has invalid weekly quotas: {plan_path}")
        try:
            quotas = {int(week): quota for week, quota in quotas.items()}
        except (TypeError, ValueError):
            raise RuntimeError(f"Sampling plan has invalid weekly quotas: {plan_path}") from None
        if (
            set(quotas) != set(range(1, STRATA_PER_YEAR + 1))
            or any(not isinstance(quota, int) or quota < 0 for quota in quotas.values())
            or sum(quotas.values()) != target
        ):
            raise RuntimeError(f"Sampling plan has invalid weekly quotas: {plan_path}")
        seed = plan["seed"]
    else:
        seed = (
            requested_seed
            if requested_seed is not None
            else random.SystemRandom().randint(0, 2**32 - 1)
        )
        quotas = weekly_quotas(target, random.Random(seed))
        write_checkpoint(
            plan_path,
            {
                "algorithm": ALGORITHM_VERSION,
                "year": year,
                "target": target,
                "seed": seed,
                "weekly_quotas": {str(week): quotas[week] for week in quotas},
            },
        )

    strata = {}
    for week, from_date, to_date in weekly_ranges(year):
        strata[week] = {
            "week": week,
            "from_date": from_date,
            "to_date": to_date,
            "quota": quotas[week],
        }
    return seed, strata


def read_checkpoint(path: Path, year: int, stratum: dict) -> dict:
    try:
        checkpoint = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError(f"Could not read weekly checkpoint: {path}") from None
    if not isinstance(checkpoint, dict):
        raise RuntimeError(f"Weekly checkpoint is not a JSON object: {path}")
    expected = {
        "algorithm": ALGORITHM_VERSION,
        "year": year,
        "week": stratum["week"],
        "from_date": stratum["from_date"].isoformat(),
        "to_date": stratum["to_date"].isoformat(),
        "weekly_target": stratum["quota"],
    }
    if any(checkpoint.get(key) != value for key, value in expected.items()):
        raise RuntimeError(f"Weekly checkpoint does not match its sampling plan: {path}")
    for field in ("articles", "attempts", "candidate_pages", "pages_attempted"):
        if not isinstance(checkpoint.get(field), list):
            raise RuntimeError(f"Weekly checkpoint has invalid {field}: {path}")
    candidate_pages = checkpoint["candidate_pages"]
    pages_attempted = checkpoint["pages_attempted"]
    if (
        any(not isinstance(page, int) or page < 1 for page in candidate_pages)
        or len(candidate_pages) != len(set(candidate_pages))
        or any(page not in candidate_pages for page in pages_attempted)
        or len(pages_attempted) != len(set(pages_attempted))
    ):
        raise RuntimeError(f"Weekly checkpoint page sampling plan is invalid: {path}")
    if checkpoint.get("status") not in {"in_progress", "complete"}:
        raise RuntimeError(f"Weekly checkpoint has invalid status: {path}")
    if checkpoint.get("saved_count") != len(checkpoint["articles"]):
        raise RuntimeError(f"Weekly checkpoint count does not match saved articles: {path}")
    rejected_articles = checkpoint.setdefault("rejected_articles", [])
    if not isinstance(rejected_articles, list):
        raise RuntimeError(f"Weekly checkpoint has invalid rejected_articles: {path}")
    return checkpoint


def new_checkpoint(
    client: GuardianClient,
    year: int,
    stratum: dict,
    seed: int,
) -> dict:
    response = client.search(
        stratum["from_date"],
        stratum["to_date"],
        page=1,
        page_size=1,
        include_body=False,
    )
    total_matches = response.get("total", 0)
    if not isinstance(total_matches, int) or total_matches < 0:
        raise RuntimeError(f"Guardian returned invalid match count for week {stratum['week']}.")
    page_count = (total_matches + PAGE_SIZE - 1) // PAGE_SIZE
    candidate_pages = list(range(1, page_count + 1))
    random.Random(f"{seed}:{stratum['week']}:pages").shuffle(candidate_pages)
    return {
        "algorithm": ALGORITHM_VERSION,
        "source": "Guardian Open Platform",
        "section": "Politics",
        "year": year,
        "week": stratum["week"],
        "from_date": stratum["from_date"].isoformat(),
        "to_date": stratum["to_date"].isoformat(),
        "weekly_target": stratum["quota"],
        "total_matches": total_matches,
        "candidate_page_size": PAGE_SIZE,
        "candidate_pages": candidate_pages,
        "pages_attempted": [],
        "attempts": [],
        "rejected_articles": [],
        "saved_count": 0,
        "shortfall": stratum["quota"],
        "sampling_seed": seed,
        "status": "in_progress",
        "collected_at_utc": datetime.now(timezone.utc).isoformat(),
        "articles": [],
    }


def collect_week(
    client: GuardianClient,
    year: int,
    stratum: dict,
    seed: int,
    output_path: Path,
    existing_ids: set[str],
) -> dict:
    if output_path.exists():
        checkpoint = read_checkpoint(output_path, year, stratum)
        readable_articles = [
            article for article in checkpoint["articles"] if has_readable_text(article)
        ]
        rejected_articles = [
            article for article in checkpoint["articles"] if not has_readable_text(article)
        ]
        if rejected_articles:
            checkpoint["rejected_articles"].extend(
                {
                    "id": article.get("id"),
                    "reason": "no-readable-text",
                }
                for article in rejected_articles
            )
            checkpoint["articles"] = readable_articles
            checkpoint["saved_count"] = len(readable_articles)
            checkpoint["shortfall"] = max(
                0, stratum["quota"] - checkpoint["saved_count"]
            )
            pages_exhausted = (
                len(checkpoint["pages_attempted"])
                == len(checkpoint["candidate_pages"])
            )
            checkpoint["status"] = (
                "complete"
                if checkpoint["shortfall"] == 0 or pages_exhausted
                else "in_progress"
            )
            write_checkpoint(output_path, checkpoint)
            for article in rejected_articles:
                print(
                    f"  week {stratum['week']:02d}: removing article "
                    f"{article.get('id', 'unknown')} because its body has no readable text."
                )
    else:
        checkpoint = new_checkpoint(client, year, stratum, seed)
        write_checkpoint(output_path, checkpoint)

    if checkpoint["status"] == "complete":
        return checkpoint

    accepted_ids = set(existing_ids)
    accepted_ids.update(
        article["id"] for article in checkpoint["articles"] if article.get("id")
    )
    attempted_pages = set(checkpoint["pages_attempted"])
    remaining_pages = [
        page for page in checkpoint["candidate_pages"] if page not in attempted_pages
    ]

    for page in remaining_pages:
        if checkpoint["saved_count"] >= stratum["quota"]:
            break
        response = client.search(
            stratum["from_date"],
            stratum["to_date"],
            page=page,
            page_size=PAGE_SIZE,
            include_body=True,
        )
        results = response.get("results", [])
        if not isinstance(results, list):
            raise RuntimeError(f"Guardian returned invalid results for week {stratum['week']}.")

        candidates = []
        seen_on_page = set()
        unreadable_text_candidates = 0
        for result in results:
            article = article_record(result)
            if article is None or not article.get("id"):
                continue
            if not has_readable_text(article):
                unreadable_text_candidates += 1
                continue
            if article["id"] in accepted_ids or article["id"] in seen_on_page:
                continue
            seen_on_page.add(article["id"])
            candidates.append(article)
        random.Random(f"{seed}:{stratum['week']}:{page}:articles").shuffle(candidates)

        selected = candidates[: stratum["quota"] - checkpoint["saved_count"]]
        checkpoint["pages_attempted"].append(page)
        checkpoint["attempts"].append(
            {
                "page": page,
                "results_returned": len(results),
                "full_text_candidates": len(candidates),
                "unreadable_text_candidates": unreadable_text_candidates,
                "selected_count": len(selected),
                "outcome": "selected" if selected else "no-readable-full-text",
            }
        )
        checkpoint["articles"].extend(selected)
        accepted_ids.update(article["id"] for article in selected)
        checkpoint["saved_count"] = len(checkpoint["articles"])
        checkpoint["shortfall"] = max(
            0, stratum["quota"] - checkpoint["saved_count"]
        )
        checkpoint["status"] = (
            "complete"
            if checkpoint["shortfall"] == 0
            or len(checkpoint["pages_attempted"]) == len(checkpoint["candidate_pages"])
            else "in_progress"
        )
        write_checkpoint(output_path, checkpoint)
        print(
            f"  week {stratum['week']:02d}, page {page}: "
            f"{len(results)} results, {len(candidates)} usable candidates, "
            f"saved {checkpoint['saved_count']}/{stratum['quota']}."
        )
        if checkpoint["status"] == "complete":
            break

    if checkpoint["status"] == "in_progress":
        checkpoint["status"] = "complete"
        write_checkpoint(output_path, checkpoint)
    return checkpoint


def year_checkpoint_paths(year: int, directory: Path) -> list[Path]:
    return sorted(directory.glob(f"{year}-week-??.json"))


def is_year_complete(year: int, directory: Path) -> bool:
    paths = year_checkpoint_paths(year, directory)
    if len(paths) != STRATA_PER_YEAR:
        return False
    weeks = set()
    for path in paths:
        try:
            checkpoint = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return False
        if (
            not isinstance(checkpoint, dict)
            or checkpoint.get("algorithm") != ALGORITHM_VERSION
            or checkpoint.get("year") != year
            or checkpoint.get("status") != "complete"
        ):
            return False
        weeks.add(checkpoint.get("week"))
    return weeks == set(range(1, STRATA_PER_YEAR + 1))


def collect_year(
    client: GuardianClient,
    year: int,
    target: int,
    requested_seed: int | None,
    raw_root: Path,
) -> tuple[bool, int, int]:
    directory = raw_root / str(year)
    directory.mkdir(parents=True, exist_ok=True)
    seed, strata = load_or_create_plan(directory, year, target, requested_seed)
    seen_ids: set[str] = set()
    saved = 0
    shortfall = 0

    print(f"Year {year}: target={target}; weekly-page sampling; seed={seed}.")
    for week in range(1, STRATA_PER_YEAR + 1):
        stratum = strata[week]
        path = directory / f"{year}-week-{week:02d}.json"
        checkpoint = collect_week(
            client=client,
            year=year,
            stratum=stratum,
            seed=seed,
            output_path=path,
            existing_ids=seen_ids,
        )
        for article in checkpoint["articles"]:
            article_id = article.get("id")
            if article_id and article_id in seen_ids:
                raise RuntimeError(f"Duplicate article ID in {year} checkpoints: {article_id}")
            if article_id:
                seen_ids.add(article_id)
        saved += checkpoint["saved_count"]
        shortfall += checkpoint["shortfall"]
        if not checkpoint["attempts"] and not checkpoint["total_matches"]:
            print(f"  week {week:02d}: no matching articles.")

    return is_year_complete(year, directory), saved, shortfall


def main() -> int:
    last_complete_year = date.today().year - 1
    parser = argparse.ArgumentParser(
        description=(
            "Collect a weekly-stratified Guardian dataset efficiently by sampling "
            "multiple full-text articles from randomly selected result pages."
        )
    )
    parser.add_argument("--start-year", type=int, default=2000)
    parser.add_argument("--end-year", type=int, default=last_complete_year)
    parser.add_argument("--target", type=int, default=100)
    parser.add_argument("--seed", type=int, help="Base seed for reproducible collection.")
    parser.add_argument(
        "--daily-request-limit",
        type=int,
        default=DEFAULT_DAILY_REQUEST_LIMIT,
        help=f"Tracked requests per UTC day (default: {DEFAULT_DAILY_REQUEST_LIMIT}).",
    )
    parser.add_argument(
        "--raw-root",
        type=Path,
        default=Path("data") / "guardian" / "weekly" / "raw",
    )
    parser.add_argument(
        "--clean-root",
        type=Path,
        default=Path("data") / "guardian" / "weekly" / "cleaned",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data") / "guardian" / "analysis",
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

    raw_root = args.raw_root
    clean_root = args.clean_root
    output_directory = args.output
    budget_path = raw_root.parent / ".request-budget.json"
    try:
        raw_root.mkdir(parents=True, exist_ok=True)
        budget_path.parent.mkdir(parents=True, exist_ok=True)
        budget = DailyRequestBudget(budget_path, args.daily_request_limit)
        client = GuardianClient(api_key, request_budget=budget)
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Could not initialize collection: {error}", file=sys.stderr)
        return 1

    print(
        f"Collection range: {args.start_year}-{args.end_year}; target={args.target}/year; "
        f"request budget={budget.used}/{budget.limit} used today (UTC)."
    )
    paused = False
    total_years_saved = 0
    try:
        for year in range(args.start_year, args.end_year + 1):
            seed = args.seed + (year - args.start_year) if args.seed is not None else None
            complete, saved, shortfall = collect_year(
                client=client,
                year=year,
                target=args.target,
                requested_seed=seed,
                raw_root=raw_root,
            )
            if not complete:
                raise RuntimeError(f"Year {year} did not produce all 52 weekly checkpoints.")
            clean_year(year, raw_root / str(year), clean_root / str(year))
            total_years_saved += saved
            print(
                f"Year {year} complete: {saved} articles; "
                f"unfilled weekly slots={shortfall}."
            )
    except RequestBudgetExceeded:
        paused = True
        print(
            f"Paused at the daily request limit ({budget.used}/{budget.limit}); "
            "completed page results are checkpointed."
        )
    except (OSError, RuntimeError) as error:
        print(f"Collection stopped: {error}", file=sys.stderr)
        print("Completed pages and weeks are saved for resumption.", file=sys.stderr)
        return 1

    ready_years = [
        year
        for year in range(args.start_year, args.end_year + 1)
        if is_year_complete(year, raw_root / str(year))
        and (clean_root / str(year)).is_dir()
    ]
    if ready_years:
        try:
            article_count, stratum_count, shortfalls = export_dataset(
                ready_years,
                clean_root,
                output_directory,
            )
        except (OSError, RuntimeError) as error:
            print(f"Could not refresh analysis tables: {error}", file=sys.stderr)
            return 1
        print(
            f"Exported {article_count} articles and {stratum_count} weekly strata "
            f"for {len(ready_years)} complete years; shortfalls={shortfalls}."
        )
    print(f"Tracked requests today: {budget.used}/{budget.limit} (UTC).")
    if paused or ready_years and ready_years[-1] < args.end_year:
        print("Rerun the same command after the daily request budget resets to resume.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
