import random
from datetime import date, timedelta


STRATA_PER_YEAR = 52
MAX_TARGET = 100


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
    if target < 1:
        raise ValueError("target must be positive")
    if target > MAX_TARGET:
        raise ValueError(f"target must not exceed {MAX_TARGET}")

    base, remainder = divmod(target, STRATA_PER_YEAR)
    quotas = {week: base for week in range(1, STRATA_PER_YEAR + 1)}
    for week in rng.sample(range(1, STRATA_PER_YEAR + 1), remainder):
        quotas[week] += 1
    return quotas
