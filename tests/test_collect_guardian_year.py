import json
import random
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from scripts.collect_guardian_year import (
    collect_month,
    load_or_create_plan,
    month_range,
    monthly_quotas,
    read_checkpoint,
)
from scripts.collect_guardian_weekly import (
    collect_week,
    load_or_create_plan as load_or_create_weekly_plan,
    weekly_quotas,
    weekly_ranges,
)


class StubGuardianClient:
    def __init__(self, total: int, results: list[dict]) -> None:
        self.total = total
        self.results = results
        self.calls: list[dict] = []

    def search(
        self,
        from_date: date,
        to_date: date,
        page: int,
        page_size: int,
        include_body: bool,
    ) -> dict:
        self.calls.append(
            {
                "from_date": from_date,
                "to_date": to_date,
                "page": page,
                "page_size": page_size,
                "include_body": include_body,
            }
        )
        if include_body:
            return {"total": self.total, "results": self.results}
        return {"total": self.total}


class StubWeeklyGuardianClient:
    def __init__(self, total: int, missing_body_ranks: set[int] | None = None) -> None:
        self.total = total
        self.missing_body_ranks = missing_body_ranks or set()
        self.calls: list[dict] = []

    def search(
        self,
        from_date: date,
        to_date: date,
        page: int,
        page_size: int,
        include_body: bool,
    ) -> dict:
        self.calls.append(
            {
                "from_date": from_date,
                "to_date": to_date,
                "page": page,
                "page_size": page_size,
                "include_body": include_body,
            }
        )
        if not include_body:
            return {"total": self.total}

        first_rank = (page - 1) * page_size + 1
        results = []
        for rank in range(first_rank, min(first_rank + page_size, self.total + 1)):
            fields = {"wordcount": "3"}
            if rank not in self.missing_body_ranks:
                fields["body"] = f"Article body {rank}"
            results.append(
                {
                    "id": f"politics/story-{rank}",
                    "webPublicationDate": from_date.isoformat() + "T12:00:00Z",
                    "sectionName": "Politics",
                    "webTitle": f"Story {rank}",
                    "webUrl": f"https://example.test/{rank}",
                    "fields": fields,
                }
            )
        return {"total": self.total, "results": results}


class CollectGuardianYearTests(unittest.TestCase):
    def test_monthly_quotas_are_even_and_sum_to_target(self) -> None:
        quotas = monthly_quotas(100, random.Random(2000))

        self.assertEqual(sum(quotas.values()), 100)
        self.assertEqual(set(quotas.values()), {8, 9})

    def test_month_range_handles_leap_year(self) -> None:
        self.assertEqual(
            month_range(2000, 2),
            (date(2000, 2, 1), date(2000, 2, 29)),
        )

    def test_collect_month_saves_sample_and_resume_metadata(self) -> None:
        results = [
            {
                "id": f"politics/story-{index}",
                "webPublicationDate": "2000-01-15T12:00:00Z",
                "sectionName": "Politics",
                "webTitle": f"Story {index}",
                "webUrl": f"https://example.test/{index}",
                "fields": {"body": f"Article body {index}", "wordcount": "3"},
            }
            for index in range(50)
        ]
        client = StubGuardianClient(total=72, results=results)

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "2000-01.json"
            checkpoint = collect_month(
                client=client,
                year=2000,
                month=1,
                quota=8,
                rng=random.Random("test:1"),
                seed=7,
                output_path=path,
            )
            saved_checkpoint = read_checkpoint(path, 2000, 1)

        self.assertEqual(len(client.calls), 2)
        self.assertEqual(client.calls[0]["page_size"], 1)
        self.assertFalse(client.calls[0]["include_body"])
        self.assertTrue(client.calls[1]["include_body"])
        self.assertEqual(client.calls[1]["page"], checkpoint["candidate_page"])
        self.assertEqual(checkpoint["total_matches"], 72)
        self.assertEqual(checkpoint["saved_count"], 8)
        self.assertEqual(checkpoint["shortfall"], 0)
        self.assertEqual(len(saved_checkpoint["articles"]), 8)
        self.assertEqual(
            len({article["id"] for article in saved_checkpoint["articles"]}),
            8,
        )

    def test_monthly_quotas_are_reproducible(self) -> None:
        first = monthly_quotas(100, random.Random(123))
        second = monthly_quotas(100, random.Random(123))

        self.assertEqual(first, second)

    def test_sampling_plan_is_stable_when_resuming(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            first_seed, first_quotas = load_or_create_plan(directory, 2000, 100, 17)
            resumed_seed, resumed_quotas = load_or_create_plan(directory, 2000, 100, None)

        self.assertEqual(first_seed, resumed_seed)
        self.assertEqual(first_quotas, resumed_quotas)
        self.assertEqual(sum(resumed_quotas.values()), 100)

    def test_weekly_ranges_cover_leap_year_without_gaps(self) -> None:
        ranges = weekly_ranges(2000)

        self.assertEqual(len(ranges), 52)
        self.assertEqual(ranges[0][1], date(2000, 1, 1))
        self.assertEqual(ranges[-1][2], date(2000, 12, 31))
        self.assertEqual({(end - start).days + 1 for _, start, end in ranges}, {7, 8})
        for previous, current in zip(ranges, ranges[1:]):
            self.assertEqual(previous[2] + timedelta(days=1), current[1])

    def test_weekly_quotas_are_even_and_reproducible(self) -> None:
        first = weekly_quotas(100, random.Random(2000))
        second = weekly_quotas(100, random.Random(2000))

        self.assertEqual(first, second)
        self.assertEqual(sum(first.values()), 100)
        self.assertEqual(set(first.values()), {1, 2})

    def test_weekly_plan_resumes_same_strata_and_seed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            seed, strata = load_or_create_weekly_plan(directory, 2000, 100, 19)
            resumed_seed, resumed_strata = load_or_create_weekly_plan(
                directory, 2000, 100, None
            )

        self.assertEqual(seed, resumed_seed)
        self.assertEqual(strata, resumed_strata)
        self.assertEqual(strata[1]["from_date"], date(2000, 1, 1))

    def test_week_collects_exact_random_ranks(self) -> None:
        rng = random.Random(42)
        expected_ranks = rng.sample(range(1, 101), 6)[:2]
        client = StubWeeklyGuardianClient(total=100)
        stratum = {
            "week": 1,
            "from_date": date(2000, 1, 1),
            "to_date": date(2000, 1, 7),
            "quota": 2,
        }

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "week-01.json"
            checkpoint = collect_week(
                client=client,
                year=2000,
                stratum=stratum,
                rng=random.Random(42),
                seed=42,
                output_path=path,
                existing_ids=set(),
            )
            saved = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(checkpoint["selected_ranks"], expected_ranks)
        self.assertEqual(
            {article["id"] for article in saved["articles"]},
            {f"politics/story-{rank}" for rank in expected_ranks},
        )
        self.assertEqual(checkpoint["saved_count"], 2)

    def test_week_retries_random_ranks_when_text_is_missing(self) -> None:
        rng = random.Random(5)
        candidate_ranks = rng.sample(range(1, 101), 3)
        client = StubWeeklyGuardianClient(total=100, missing_body_ranks={candidate_ranks[0]})
        stratum = {
            "week": 2,
            "from_date": date(2000, 1, 8),
            "to_date": date(2000, 1, 14),
            "quota": 1,
        }

        with tempfile.TemporaryDirectory() as temporary_directory:
            checkpoint = collect_week(
                client=client,
                year=2000,
                stratum=stratum,
                rng=random.Random(5),
                seed=5,
                output_path=Path(temporary_directory) / "week-02.json",
                existing_ids=set(),
            )

        self.assertEqual(checkpoint["candidate_ranks_attempted"], 2)
        self.assertEqual(checkpoint["attempts"][0]["outcome"], "no-full-text")
        self.assertEqual(checkpoint["attempts"][1]["outcome"], "selected")
        self.assertEqual(checkpoint["saved_count"], 1)

    def test_week_does_not_repeat_ids_from_prior_checkpoints(self) -> None:
        rng = random.Random(8)
        first_rank = rng.sample(range(1, 101), 3)[0]
        client = StubWeeklyGuardianClient(total=100)
        stratum = {
            "week": 3,
            "from_date": date(2000, 1, 15),
            "to_date": date(2000, 1, 21),
            "quota": 1,
        }

        with tempfile.TemporaryDirectory() as temporary_directory:
            checkpoint = collect_week(
                client=client,
                year=2000,
                stratum=stratum,
                rng=random.Random(8),
                seed=8,
                output_path=Path(temporary_directory) / "week-03.json",
                existing_ids={f"politics/story-{first_rank}"},
            )

        self.assertEqual(checkpoint["attempts"][0]["outcome"], "duplicate")
        self.assertEqual(checkpoint["saved_count"], 1)
        self.assertNotEqual(
            checkpoint["articles"][0]["id"],
            f"politics/story-{first_rank}",
        )

    def test_week_retry_resumes_from_saved_rank_attempts(self) -> None:
        initial_rng = random.Random(12)
        initial_ranks = initial_rng.sample(range(1, 101), 3)
        client = StubWeeklyGuardianClient(
            total=100,
            missing_body_ranks=set(initial_ranks),
        )
        stratum = {
            "week": 4,
            "from_date": date(2000, 1, 22),
            "to_date": date(2000, 1, 28),
            "quota": 1,
        }

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "week-04.json"
            partial = collect_week(
                client=client,
                year=2000,
                stratum=stratum,
                rng=random.Random(12),
                seed=12,
                output_path=path,
                existing_ids=set(),
            )
            retry = collect_week(
                client=client,
                year=2000,
                stratum=stratum,
                rng=random.Random(13),
                seed=12,
                output_path=path,
                existing_ids=set(),
                prior_checkpoint=partial,
            )

        self.assertEqual(partial["shortfall"], 1)
        self.assertEqual(retry["shortfall"], 0)
        self.assertEqual(retry["saved_count"], 1)
        self.assertEqual(retry["candidate_ranks_attempted"], 4)
        self.assertTrue(
            set(initial_ranks).isdisjoint(
                {attempt["rank"] for attempt in retry["attempts"][3:]}
            )
        )


if __name__ == "__main__":
    unittest.main()
