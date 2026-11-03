import argparse
import json
import math
import os
import random
import sys
from calendar import monthrange
from datetime import date, datetime, timezone
from pathlib import Path

if __package__:
    from .guardian_api import GuardianClient, article_record, write_checkpoint
else:
    from guardian_api import GuardianClient, article_record, write_checkpoint


PAGE_SIZE = 50


def month_range(year: int, month: int) -> tuple[date, date]:
    first = date(year, month, 1)
    last = date(year, month, monthrange(year, month)[1])
    return first, last


def monthly_quotas(target: int, rng: random.Random) -> dict[int, int]:
    base, extra = divmod(target, 12)
    months = list(range(1, 13))
    rng.shuffle(months)
    bonus_months = set(months[:extra])
    return {month: base + (month in bonus_months) for month in range(1, 13)}


def read_checkpoint(path: Path, year: int, month: int) -> dict:
    try:
        checkpoint = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise RuntimeError(f"Existing checkpoint is unreadable: {path}") from None
    if not isinstance(checkpoint, dict):
        raise RuntimeError(f"Existing checkpoint has an invalid format: {path}")
    if checkpoint.get("year") != year or checkpoint.get("month") != month:
        raise RuntimeError(f"Existing checkpoint has unexpected month metadata: {path}")
    if not isinstance(checkpoint.get("articles"), list):
        raise RuntimeError(f"Existing checkpoint has no valid article list: {path}")
    return checkpoint


def load_or_create_plan(
    output_directory: Path,
    year: int,
    target: int,
    requested_seed: int | None,
) -> tuple[int, dict[int, int]]:
    plan_path = output_directory / "sampling-plan.json"
    if plan_path.exists():
        try:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise RuntimeError(f"Existing sampling plan is unreadable: {plan_path}") from None
        if not isinstance(plan, dict) or plan.get("year") != year:
            raise RuntimeError(f"Existing sampling plan has unexpected metadata: {plan_path}")
        if plan.get("target") != target:
            raise RuntimeError(
                f"Sampling plan targets {plan.get('target')} articles; rerun with "
                f"--target {plan.get('target')} to resume."
            )
        seed = plan.get("seed")
        serialized_quotas = plan.get("monthly_quotas")
        if not isinstance(seed, int) or not isinstance(serialized_quotas, dict):
            raise RuntimeError(f"Existing sampling plan is invalid: {plan_path}")
        if requested_seed is not None and requested_seed != seed:
            raise RuntimeError(
                f"Sampling plan uses seed {seed}; rerun without --seed or with "
                f"--seed {seed} to resume."
            )
        try:
            quotas = {int(month): quota for month, quota in serialized_quotas.items()}
        except (TypeError, ValueError):
            raise RuntimeError(f"Existing monthly quotas are invalid: {plan_path}") from None
        if (
            set(quotas) != set(range(1, 13))
            or any(not isinstance(quota, int) or quota < 0 for quota in quotas.values())
            or sum(quotas.values()) != target
        ):
            raise RuntimeError(f"Existing monthly quotas are invalid: {plan_path}")
        return seed, quotas

    seed = requested_seed
    if seed is None:
        seed = random.SystemRandom().randint(0, 2**32 - 1)
    quotas = monthly_quotas(target, random.Random(seed))
    plan = {
        "year": year,
        "target": target,
        "seed": seed,
        "monthly_quotas": {str(month): quotas[month] for month in range(1, 13)},
    }
    write_checkpoint(plan_path, plan)
    return seed, quotas


def collect_month(
    client: GuardianClient,
    year: int,
    month: int,
    quota: int,
    rng: random.Random,
    seed: int,
    output_path: Path,
) -> dict:
    first, last = month_range(year, month)
    inventory = client.search(first, last, page=1, page_size=1, include_body=False)
    total_matches = inventory.get("total", 0)
    if not isinstance(total_matches, int) or total_matches < 0:
        raise RuntimeError(f"Guardian returned an invalid result count for {year}-{month:02d}.")

    random_result = rng.randint(1, total_matches) if total_matches else 0
    page = math.ceil(random_result / PAGE_SIZE) if random_result else 1
    results: list[dict] = []
    if total_matches:
        result_page = client.search(
            first,
            last,
            page=page,
            page_size=PAGE_SIZE,
            include_body=True,
        )
        results = result_page.get("results", [])
        if not isinstance(results, list):
            raise RuntimeError(f"Guardian returned invalid results for {year}-{month:02d}.")

    candidates = [record for result in results if (record := article_record(result))]
    selected = rng.sample(candidates, min(quota, len(candidates)))
    checkpoint = {
        "source": "Guardian Open Platform",
        "section": "Politics",
        "year": year,
        "month": month,
        "from_date": first.isoformat(),
        "to_date": last.isoformat(),
        "monthly_target": quota,
        "total_matches": total_matches,
        "candidate_page": page,
        "candidate_page_size": PAGE_SIZE,
        "candidates_with_full_text": len(candidates),
        "saved_count": len(selected),
        "shortfall": max(0, quota - len(selected)),
        "sampling_seed": seed,
        "collected_at_utc": datetime.now(timezone.utc).isoformat(),
        "articles": selected,
    }
    write_checkpoint(output_path, checkpoint)
    return checkpoint


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Collect a randomly sampled, month-stratified year of Guardian Politics articles."
    )
    parser.add_argument("--year", type=int, required=True, help="Calendar year to collect (2000 onward).")
    parser.add_argument(
        "--target",
        type=int,
        default=100,
        help="Target article count for the year, split as evenly as possible across months (default: 100).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        help="Optional random seed for reproducible page and article selection.",
    )
    args = parser.parse_args()

    if args.year < 2000 or args.year >= date.today().year:
        parser.error(f"--year must be between 2000 and {date.today().year - 1}.")
    if args.target < 1:
        parser.error("--target must be at least 1.")

    api_key = os.environ.get("GUARDIAN_API_KEY")
    if not api_key:
        print("GUARDIAN_API_KEY is not set in this terminal.", file=sys.stderr)
        return 1

    output_directory = Path("data") / "guardian" / str(args.year)
    try:
        output_directory.mkdir(parents=True, exist_ok=True)
        seed, quotas = load_or_create_plan(
            output_directory,
            args.year,
            args.target,
            args.seed,
        )
    except (OSError, RuntimeError) as error:
        print(f"Could not prepare collection: {error}", file=sys.stderr)
        return 1

    print(f"Collecting {args.year}; annual target={args.target}; random seed={seed}.")
    print(f"Monthly checkpoints: {output_directory} (existing months will be resumed).")
    client = GuardianClient(api_key)
    total_saved = 0
    total_matches = 0
    total_shortfall = 0

    try:
        for month in range(1, 13):
            checkpoint_path = output_directory / f"{args.year}-{month:02d}.json"
            if checkpoint_path.exists():
                checkpoint = read_checkpoint(checkpoint_path, args.year, month)
                print(
                    f"{args.year}-{month:02d}: resumed "
                    f"{checkpoint['saved_count']}/{checkpoint['monthly_target']} "
                    f"articles; {checkpoint['total_matches']} matches."
                )
            else:
                checkpoint = collect_month(
                    client,
                    args.year,
                    month,
                    quotas[month],
                    random.Random(f"{seed}:{month}"),
                    seed,
                    checkpoint_path,
                )
                print(
                    f"{args.year}-{month:02d}: {checkpoint['total_matches']} matches; "
                    f"{checkpoint['candidates_with_full_text']} full-text candidates "
                    f"on sampled page; saved {checkpoint['saved_count']}/"
                    f"{checkpoint['monthly_target']}."
                )

            total_saved += checkpoint["saved_count"]
            total_matches += checkpoint["total_matches"]
            total_shortfall += checkpoint["shortfall"]
    except RuntimeError as error:
        print(f"Collection stopped: {error}", file=sys.stderr)
        print("Completed monthly checkpoints are saved and can be resumed.", file=sys.stderr)
        return 1

    print(
        f"Year complete: {total_saved}/{args.target} articles saved across 12 months; "
        f"{total_matches} total monthly matches."
    )
    if total_shortfall:
        print(
            f"Warning: {total_shortfall} monthly target slots could not be filled "
            "from the sampled result pages."
        )
    print("Checkpoints contain monthly match counts and are ignored by Git.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
