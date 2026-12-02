import csv
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from scripts.processing.export_guardian_dataset import export_dataset


class ExportGuardianDatasetTests(unittest.TestCase):
    def _create_cleaned_year(
        self,
        root: Path,
        year: int,
        algorithm: str = "weekly-random-rank-v1",
    ) -> None:
        year_directory = root / str(year)
        year_directory.mkdir(parents=True)
        start = date(year, 1, 1)
        year_end = date(year + 1, 1, 1)
        days = (year_end - start).days
        for index in range(52):
            from_date = start + timedelta(days=index * days // 52)
            to_date = start + timedelta(days=(index + 1) * days // 52 - 1)
            week = index + 1
            article = {
                "id": f"politics/{year}/story-{week}",
                "publication_date": from_date.isoformat() + "T12:00:00Z",
                "section": "Politics",
                "headline": f'Headline, "quoted" {year}-{week}',
                "url": f"https://example.test/{year}/{week}",
                "byline": "Reporter",
                "word_count": "3",
                "body_text_char_count": 24,
                "body_text": "Body, with commas\nand newlines.",
            }
            checkpoint = {
                "algorithm": algorithm,
                "source": "Guardian Open Platform",
                "section": "Politics",
                "year": year,
                "week": week,
                "from_date": from_date.isoformat(),
                "to_date": to_date.isoformat(),
                "weekly_target": 1,
                "total_matches": 10,
                "shortfall": 0,
                "sampling_seed": year,
                "saved_count": 1,
                "cleaner_version": "guardian-html-text-v1",
                "articles": [article],
            }
            path = year_directory / f"{year}-week-{week:02d}.json"
            path.write_text(json.dumps(checkpoint), encoding="utf-8")

    def test_exports_flat_article_and_stratum_tables(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            cleaned_root = root / "cleaned"
            output_root = root / "analysis"
            self._create_cleaned_year(cleaned_root, 2000)

            articles_count, strata_count, shortfalls = export_dataset(
                [2000],
                cleaned_root,
                output_root,
            )

            with (output_root / "articles.csv").open(
                encoding="utf-8-sig", newline=""
            ) as article_file:
                articles = list(csv.DictReader(article_file))
            with (output_root / "weekly_strata.csv").open(
                encoding="utf-8-sig", newline=""
            ) as strata_file:
                strata = list(csv.DictReader(strata_file))

        self.assertEqual((articles_count, strata_count, shortfalls), (52, 52, 0))
        self.assertEqual(len(articles), 52)
        self.assertEqual(len(strata), 52)
        self.assertEqual(articles[0]["body_text"], "Body, with commas\nand newlines.")
        self.assertEqual(articles[0]["word_count"], "3")
        self.assertEqual(articles[0]["stratum_total_matches"], "10")
        self.assertIn('"quoted"', articles[0]["headline"])

    def test_exports_rank_and_page_sampling_algorithms_together(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            cleaned_root = root / "cleaned"
            output_root = root / "analysis"
            self._create_cleaned_year(cleaned_root, 2000)
            self._create_cleaned_year(
                cleaned_root,
                2001,
                algorithm="weekly-random-page-v1",
            )

            export_dataset([2000, 2001], cleaned_root, output_root)

            with (output_root / "articles.csv").open(
                encoding="utf-8-sig", newline=""
            ) as article_file:
                articles = list(csv.DictReader(article_file))
            with (output_root / "weekly_strata.csv").open(
                encoding="utf-8-sig", newline=""
            ) as strata_file:
                strata = list(csv.DictReader(strata_file))

        self.assertEqual(
            {article["sampling_algorithm"] for article in articles},
            {"weekly-random-rank-v1", "weekly-random-page-v1"},
        )
        self.assertEqual(
            {stratum["sampling_algorithm"] for stratum in strata},
            {"weekly-random-rank-v1", "weekly-random-page-v1"},
        )

    def test_incomplete_year_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            cleaned_root = root / "cleaned"
            output_root = root / "analysis"
            self._create_cleaned_year(cleaned_root, 2000)
            (cleaned_root / "2000" / "2000-week-52.json").unlink()

            with self.assertRaisesRegex(RuntimeError, "exactly one cleaned checkpoint"):
                export_dataset([2000], cleaned_root, output_root)

    def test_duplicate_article_ids_across_years_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            cleaned_root = root / "cleaned"
            output_root = root / "analysis"
            self._create_cleaned_year(cleaned_root, 2000)
            self._create_cleaned_year(cleaned_root, 2001)
            first = cleaned_root / "2000" / "2000-week-01.json"
            checkpoint = json.loads(first.read_text(encoding="utf-8"))
            checkpoint["articles"][0]["id"] = "politics/shared"
            first.write_text(json.dumps(checkpoint), encoding="utf-8")
            second = cleaned_root / "2001" / "2001-week-01.json"
            checkpoint = json.loads(second.read_text(encoding="utf-8"))
            checkpoint["articles"][0]["id"] = "politics/shared"
            second.write_text(json.dumps(checkpoint), encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "Duplicate article ID"):
                export_dataset([2000, 2001], cleaned_root, output_root)


if __name__ == "__main__":
    unittest.main()
