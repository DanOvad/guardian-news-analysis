import argparse
import json
import math
import os
import random
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

if __package__:
    from .guardian_api import GuardianClient, article_record, write_checkpoint
else:
    from guardian_api import GuardianClient, article_record, write_checkpoint


ALGORITHM_VERSION = "weekly-random-rank-v1"
PAGE_SIZE = 50
STRATA_PER_YEAR = 52
MAX_TARGET = 100
MAX_ATTEMPTS_PER_ARTICLE = 3


def weekly_ranges(year: int) -> list[tuple[int, date, date]]:
    year_start = date(year, 1, 1)
    year_end = date(year + 1, 1, 1)
    days_in_year = (year_end - year_start).days
    ranges = []
    for index in range(STRATA_PER_YEAR):
        start_offset = index * days_in_year // STRATA_PER_YEAR
        end_offset = (index + 1) * days_in_year // STRATA_PER_YEAR
        ranges.append(
            (
                index + 1,
                year_start + timedelta(days=start_offset),
                year_start + timedelta(days=end_offset - 1),
            )
        )
    return ranges


def weekly_quotas(target: int, rng: random.Random) -> dict[int, int]:
    base, extra = divmod(target, STRATA_PER_YEAR)
    weeks = list(range(1, STRATA_PER_YEAR + 1))
    rng.shuffle(weeks)
    bonus_weeks = set(weeks[:extra])
    return {
        week: base + (week in bonus_weeks)
        for week in range(1, STRATA_PER_YEAR + 1)
    }


def load_or_create_plan(
    output_directory: Path,
    year: int,
    target: int,
    requested_seed: int | None,
) -> tuple[int, dict[int, dict]]:
    plan_path = output_directory / "sampling-plan.json"
    if plan_path.exists():
        try:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise RuntimeError(f"Existing sampling plan is unreadable: {plan_path}") from None
        if (
            not isinstance(plan, dict)
            or plan.get("year") != year
            or plan.get("algorithm") != ALGORITHM_VERSION
        ):
            raise RuntimeError(f"Existing sampling plan has unexpected metadata: {plan_path}")
        if plan.get("target") != target:
            raise RuntimeError(
                f"Sampling plan targets {plan.get('target')} articles; rerun with "
                f"--target {plan.get('target')} to resume."
            )
        seed = plan.get("seed")
        serialized_strata = plan.get("strata")
        if not isinstance(seed, int) or not isinstance(serialized_strata, list):
            raise RuntimeError(f"Existing sampling plan is invalid: {plan_path}")
        if requested_seed is not None and requested_seed != seed:
            raise RuntimeError(
                f"Sampling plan uses seed {seed}; rerun without --seed or with "
                f"--seed {seed} to resume."
            )
        strata = {}
        for entry in serialized_strata:
            if (
                not isinstance(entry, dict)
                or not isinstance(entry.get("week"), int)
                or not isinstance(entry.get("quota"), int)
                or entry["week"] in strata
            ):
                raise RuntimeError(f"Existing weekly strata are invalid: {plan_path}")
            try:
                from_date = date.fromisoformat(entry["from_date"])
                to_date = date.fromisoformat(entry["to_date"])
            except (KeyError, TypeError, ValueError):
                raise RuntimeError(f"Existing weekly date range is invalid: {plan_path}") from None
            strata[entry["week"]] = {
                "week": entry["week"],
                "from_date": from_date,
                "to_date": to_date,
                "quota": entry["quota"],
            }
        expected_ranges = weekly_ranges(year)
        if set(strata) != set(range(1, STRATA_PER_YEAR + 1)):
            raise RuntimeError(f"Existing weekly strata are incomplete: {plan_path}")
        for week, from_date, to_date in expected_ranges:
            entry = strata[week]
            if (
                entry["from_date"] != from_date
                or entry["to_date"] != to_date
                or entry["quota"] < 0
            ):
                raise RuntimeError(f"Existing weekly strata are invalid: {plan_path}")
        if sum(entry["quota"] for entry in strata.values()) != target:
            raise RuntimeError(f"Existing weekly quotas do not sum to target: {plan_path}")
        return seed, strata

    seed = requested_seed
    if seed is None:
        seed = random.SystemRandom().randint(0, 2**32 - 1)
    quotas = weekly_quotas(target, random.Random(seed))
    strata = {}
    plan_strata = []
    for week, from_date, to_date in weekly_ranges(year):
        entry = {
            "week": week,
            "from_date": from_date,
            "to_date": to_date,
            "quota": quotas[week],
        }
        strata[week] = entry
        plan_strata.append(
            {
                "week": week,
                "from_date": from_date.isoformat(),
                "to_date": to_date.isoformat(),
                "quota": quotas[week],
            }
        )
    write_checkpoint(
        plan_path,
        {
            "algorithm": ALGORITHM_VERSION,
            "year": year,
            "target": target,
            "seed": seed,
            "strata": plan_strata,
        },
    )
    return seed, strata


def read_week_checkpoint(path: Path, year: int, stratum: dict) -> dict:
    try:
        checkpoint = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise RuntimeError(f"Existing checkpoint is unreadable: {path}") from None
    if not isinstance(checkpoint, dict):
        raise RuntimeError(f"Existing checkpoint has an invalid format: {path}")
    expected = {
        "algorithm": ALGORITHM_VERSION,
        "year": year,
        "week": stratum["week"],
        "from_date": stratum["from_date"].isoformat(),
        "to_date": stratum["to_date"].isoformat(),
        "weekly_target": stratum["quota"],
    }
    if any(checkpoint.get(key) != value for key, value in expected.items()):
        raise RuntimeError(f"Existing checkpoint metadata does not match the plan: {path}")
    if not isinstance(checkpoint.get("articles"), list) or not isinstance(
        checkpoint.get("attempts"), list
    ):
        raise RuntimeError(f"Existing checkpoint has no valid article list: {path}")
    if (
        checkpoint.get("saved_count") != len(checkpoint["articles"])
        or not isinstance(checkpoint.get("total_matches"), int)
        or checkpoint["total_matches"] < 0
        or checkpoint.get("shortfall")
        != max(0, stratum["quota"] - checkpoint["saved_count"])
    ):
        raise RuntimeError(f"Existing checkpoint counts are invalid: {path}")
    return checkpoint


def collect_week(
    client: GuardianClient,
    year: int,
    stratum: dict,
    rng: random.Random,
    seed: int,
    output_path: Path,
    existing_ids: set[str],
    prior_checkpoint: dict | None = None,
) -> dict:
    from_date = stratum["from_date"]
    to_date = stratum["to_date"]
    quota = stratum["quota"]
    week = stratum["week"]
    if prior_checkpoint is None:
        inventory = client.search(from_date, to_date, page=1, page_size=1, include_body=False)
        total_matches = inventory.get("total", 0)
        if not isinstance(total_matches, int) or total_matches < 0:
            raise RuntimeError(f"Guardian returned an invalid result count for week {week}.")
        articles = []
        attempts = []
    else:
        total_matches = prior_checkpoint["total_matches"]
        articles = list(prior_checkpoint["articles"])
        attempts = list(prior_checkpoint["attempts"])

    attempted_ranks = {attempt.get("rank") for attempt in attempts}
    remaining_slots = max(0, quota - len(articles))
    available_ranks = [
        rank
        for rank in range(1, total_matches + 1)
        if rank not in attempted_ranks
    ]
    article_limit = min(
        len(available_ranks),
        remaining_slots * MAX_ATTEMPTS_PER_ARTICLE,
    )
    candidate_ranks = rng.sample(available_ranks, article_limit)
    page_cache: dict[int, list[dict]] = {}
    selected_ids = set(existing_ids)
    selected_ids.update(article["id"] for article in articles if article.get("id"))

    for rank in candidate_ranks:
        if len(articles) == quota:
            break
        page = math.ceil(rank / PAGE_SIZE)
        offset = (rank - 1) % PAGE_SIZE
        if page not in page_cache:
            page_response = client.search(
                from_date,
                to_date,
                page=page,
                page_size=PAGE_SIZE,
                include_body=True,
            )
            results = page_response.get("results", [])
            if not isinstance(results, list):
                raise RuntimeError(f"Guardian returned invalid results for week {week}.")
            page_cache[page] = results

        page_results = page_cache[page]
        attempt = {"rank": rank, "page": page}
        if offset >= len(page_results):
            attempt["outcome"] = "rank-not-returned"
        else:
            result = page_results[offset]
            article = article_record(result)
            if article is None:
                attempt["outcome"] = "no-full-text"
            elif not article.get("id"):
                attempt["outcome"] = "missing-article-id"
            elif article["id"] in selected_ids:
                attempt["outcome"] = "duplicate"
            else:
                attempt["outcome"] = "selected"
                attempt["article_id"] = article["id"]
                selected_ids.add(article["id"])
                articles.append(article)
        attempts.append(attempt)

    checkpoint = {
        "algorithm": ALGORITHM_VERSION,
        "source": "Guardian Open Platform",
        "section": "Politics",
        "year": year,
        "week": week,
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "weekly_target": quota,
        "total_matches": total_matches,
        "candidate_ranks_attempted": len(attempts),
        "selected_ranks": [attempt["rank"] for attempt in attempts if attempt["outcome"] == "selected"],
        "shortfall": max(0, quota - len(articles)),
        "sampling_seed": seed,
        "collected_at_utc": datetime.now(timezone.utc).isoformat(),
        "attempts": attempts,
        "saved_count": len(articles),
        "articles": articles,
    }
    write_checkpoint(output_path, checkpoint)
    return checkpoint


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Collect a weekly-stratified random sample of Guardian Politics articles."
    )
    parser.add_argument("--year", type=int, required=True, help="Calendar year to collect (2000 onward).")
    parser.add_argument(
        "--target",
        type=int,
        default=100,
        help="Annual article target (1-100; default: 100).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        help="Optional random seed for reproducible stratification and article selection.",
    )
    args = parser.parse_args()

    if args.year < 2000 or args.year >= date.today().year:
        parser.error(f"--year must be between 2000 and {date.today().year - 1}.")
    if args.target < 1 or args.target > MAX_TARGET:
        parser.error(f"--target must be between 1 and {MAX_TARGET}.")

    api_key = os.environ.get("GUARDIAN_API_KEY")
    if not api_key:
        print("GUARDIAN_API_KEY is not set in this terminal.", file=sys.stderr)
        return 1

    output_directory = Path("data") / "guardian-weekly" / str(args.year)
    try:
        output_directory.mkdir(parents=True, exist_ok=True)
        seed, strata = load_or_create_plan(
            output_directory,
            args.year,
            args.target,
            args.seed,
        )
    except (OSError, RuntimeError) as error:
        print(f"Could not prepare collection: {error}", file=sys.stderr)
        return 1

    print(
        f"Collecting {args.year}; annual target={args.target}; "
        f"{STRATA_PER_YEAR} weekly strata; random seed={seed}."
    )
    print(f"Weekly checkpoints: {output_directory} (existing weeks will be resumed).")
    client = GuardianClient(api_key)
    seen_ids: set[str] = set()
    total_saved = 0
    total_matches = 0
    total_shortfall = 0

    try:
        for week in range(1, STRATA_PER_YEAR + 1):
            stratum = strata[week]
            checkpoint_path = output_directory / f"{args.year}-week-{week:02d}.json"
            if checkpoint_path.exists():
                checkpoint = read_week_checkpoint(checkpoint_path, args.year, stratum)
                if checkpoint["shortfall"]:
                    checkpoint = collect_week(
                        client=client,
                        year=args.year,
                        stratum=stratum,
                        rng=random.Random(f"{seed}:{week}:retry:{len(checkpoint['attempts'])}"),
                        seed=seed,
                        output_path=checkpoint_path,
                        existing_ids=seen_ids,
                        prior_checkpoint=checkpoint,
                    )
                    print(
                        f"Week {week:02d} retried remaining candidates: "
                        f"saved {checkpoint['saved_count']}/{stratum['quota']}."
                    )
                else:
                    print(
                        f"Week {week:02d} ({stratum['from_date']} to {stratum['to_date']}): "
                        f"resumed {checkpoint['saved_count']}/{stratum['quota']}; "
                        f"{checkpoint['total_matches']} matches."
                    )
            else:
                checkpoint = collect_week(
                    client=client,
                    year=args.year,
                    stratum=stratum,
                    rng=random.Random(f"{seed}:{week}"),
                    seed=seed,
                    output_path=checkpoint_path,
                    existing_ids=seen_ids,
                )
                print(
                    f"Week {week:02d} ({stratum['from_date']} to {stratum['to_date']}): "
                    f"{checkpoint['total_matches']} matches; "
                    f"{checkpoint['candidate_ranks_attempted']} ranks tried; "
                    f"saved {checkpoint['saved_count']}/{stratum['quota']}."
                )

            for article in checkpoint["articles"]:
                article_id = article.get("id")
                if article_id:
                    if article_id in seen_ids:
                        raise RuntimeError(
                            f"Duplicate article ID {article_id} in saved weekly checkpoints."
                        )
                    seen_ids.add(article_id)
            total_saved += checkpoint["saved_count"]
            total_matches += checkpoint["total_matches"]
            total_shortfall += checkpoint["shortfall"]
    except RuntimeError as error:
        print(f"Collection stopped: {error}", file=sys.stderr)
        print("Completed weekly checkpoints are saved and can be resumed.", file=sys.stderr)
        return 1

    print(
        f"Year complete: {total_saved}/{args.target} articles saved across "
        f"{STRATA_PER_YEAR} weekly strata; {total_matches} total matches."
    )
    if total_shortfall:
        print(f"Warning: {total_shortfall} weekly target slots could not be filled.")
    print("Checkpoints include random-rank attempts and are ignored by Git.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
