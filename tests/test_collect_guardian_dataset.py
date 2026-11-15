import json
import random
import tempfile
import unittest
from datetime import date
from pathlib import Path

from scripts.collect_guardian_dataset_efficient import (
    ALGORITHM_VERSION,
    collect_week as collect_efficient_week,
)
from scripts.collect_guardian_dataset import is_year_complete, week_request_bound
from scripts.collect_guardian_weekly import weekly_ranges
from scripts.guardian_api import (
    DailyRequestBudget,
    RequestBudgetExceeded,
)


class StubEfficientClient:
    def __init__(
        self,
        total: int,
        body_available: bool = True,
        fail_on_call: int | None = None,
        unreadable_pages: set[int] | None = None,
    ) -> None:
        self.total = total
        self.body_available = body_available
        self.fail_on_call = fail_on_call
        self.unreadable_pages = unreadable_pages or set()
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
        if self.fail_on_call == len(self.calls):
            raise RequestBudgetExceeded("test request budget exhausted")
        if not include_body:
            return {"total": self.total}
        first_rank = (page - 1) * page_size + 1
        results = []
        for rank in range(first_rank, min(first_rank + page_size, self.total + 1)):
            fields = {"wordcount": "4"}
            if self.body_available and page not in self.unreadable_pages:
                fields["body"] = f"<p>Article body {rank}</p>"
            elif self.body_available:
                fields["body"] = (
                    '<figure><iframe src="https://example.test/document"></iframe></figure>'
                )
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


class CollectGuardianDatasetTests(unittest.TestCase):
    def test_request_budget_persists_and_enforces_daily_limit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "budget.json"
            budget = DailyRequestBudget(path, limit=2)
            budget.reserve()
            resumed = DailyRequestBudget(path, limit=2)

            self.assertEqual(resumed.used, 1)
            self.assertEqual(resumed.remaining, 1)
            resumed.reserve()
            with self.assertRaises(RequestBudgetExceeded):
                resumed.reserve()

            state = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(state["requests_used"], 2)

    def test_week_request_bound_is_conservative(self) -> None:
        self.assertEqual(week_request_bound(None, quota=2), 7)
        checkpoint = {
            "saved_count": 1,
            "total_matches": 10,
            "attempts": [{"rank": 1}, {"rank": 4}, {"rank": 8}],
        }
        self.assertEqual(week_request_bound(checkpoint, quota=2), 3)
        self.assertEqual(week_request_bound(checkpoint, quota=1), 0)

    def test_year_complete_requires_all_52_checkpoints(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            for week, start, end in weekly_ranges(2000):
                checkpoint = {
                    "year": 2000,
                    "week": week,
                    "saved_count": 0,
                    "articles": [],
                }
                (directory / f"2000-week-{week:02d}.json").write_text(
                    json.dumps(checkpoint),
                    encoding="utf-8",
                )

            self.assertTrue(is_year_complete(2000, directory))
            (directory / "2000-week-52.json").unlink()
            self.assertFalse(is_year_complete(2000, directory))

    def test_efficient_collector_samples_multiple_articles_from_one_page(self) -> None:
        client = StubEfficientClient(total=123)
        stratum = {
            "week": 1,
            "from_date": date(2000, 1, 1),
            "to_date": date(2000, 1, 7),
            "quota": 2,
        }

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "2000-week-01.json"
            checkpoint = collect_efficient_week(
                client=client,
                year=2000,
                stratum=stratum,
                seed=1,
                output_path=path,
                existing_ids=set(),
            )

        self.assertEqual(len(client.calls), 2)
        self.assertFalse(client.calls[0]["include_body"])
        self.assertTrue(client.calls[1]["include_body"])
        self.assertEqual(client.calls[1]["page_size"], 50)
        self.assertEqual(checkpoint["algorithm"], ALGORITHM_VERSION)
        self.assertEqual(checkpoint["saved_count"], 2)
        self.assertEqual(len({article["id"] for article in checkpoint["articles"]}), 2)

    def test_efficient_collector_skips_pages_with_only_unreadable_body_html(self) -> None:
        seed = 3
        pages = [1, 2]
        random.Random(f"{seed}:1:pages").shuffle(pages)
        client = StubEfficientClient(
            total=100,
            unreadable_pages={pages[0]},
        )
        stratum = {
            "week": 1,
            "from_date": date(2000, 1, 1),
            "to_date": date(2000, 1, 7),
            "quota": 1,
        }

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "2000-week-01.json"
            checkpoint = collect_efficient_week(
                client=client,
                year=2000,
                stratum=stratum,
                seed=seed,
                output_path=path,
                existing_ids=set(),
            )

        self.assertEqual(checkpoint["status"], "complete")
        self.assertEqual(checkpoint["saved_count"], 1)
        self.assertEqual(len(checkpoint["attempts"]), 2)
        self.assertEqual(checkpoint["attempts"][0]["unreadable_text_candidates"], 50)
        self.assertEqual(checkpoint["attempts"][0]["selected_count"], 0)

    def test_efficient_collector_repairs_completed_checkpoint_with_unreadable_article(self) -> None:
        stratum = {
            "week": 1,
            "from_date": date(2000, 1, 1),
            "to_date": date(2000, 1, 7),
            "quota": 2,
        }

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "2000-week-01.json"
            initial = collect_efficient_week(
                client=StubEfficientClient(total=100),
                year=2000,
                stratum=stratum,
                seed=4,
                output_path=path,
                existing_ids=set(),
            )
            rejected_id = initial["articles"][0]["id"]
            initial["articles"][0]["body"] = (
                '<figure><iframe src="https://example.test/document"></iframe></figure>'
            )
            path.write_text(json.dumps(initial), encoding="utf-8")

            repaired = collect_efficient_week(
                client=StubEfficientClient(total=100),
                year=2000,
                stratum=stratum,
                seed=4,
                output_path=path,
                existing_ids=set(),
            )

        self.assertEqual(repaired["status"], "complete")
        self.assertEqual(repaired["saved_count"], 2)
        self.assertNotIn(rejected_id, {article["id"] for article in repaired["articles"]})
        self.assertIn(
            {"id": rejected_id, "reason": "no-readable-text"},
            repaired["rejected_articles"],
        )

    def test_efficient_collector_resumes_after_empty_full_text_page(self) -> None:
        stratum = {
            "week": 1,
            "from_date": date(2000, 1, 1),
            "to_date": date(2000, 1, 7),
            "quota": 1,
        }

        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "2000-week-01.json"
            first_client = StubEfficientClient(
                total=100,
                body_available=False,
                fail_on_call=3,
            )
            with self.assertRaises(RequestBudgetExceeded):
                collect_efficient_week(
                    client=first_client,
                    year=2000,
                    stratum=stratum,
                    seed=2,
                    output_path=path,
                    existing_ids=set(),
                )
            partial = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(partial["status"], "in_progress")
            self.assertEqual(partial["saved_count"], 0)

            second_client = StubEfficientClient(total=100, body_available=True)
            complete = collect_efficient_week(
                client=second_client,
                year=2000,
                stratum=stratum,
                seed=2,
                output_path=path,
                existing_ids=set(),
            )

        self.assertEqual(len(second_client.calls), 1)
        self.assertTrue(second_client.calls[0]["include_body"])
        self.assertEqual(complete["status"], "complete")
        self.assertEqual(complete["saved_count"], 1)
        self.assertEqual(len(complete["pages_attempted"]), 2)


if __name__ == "__main__":
    unittest.main()
