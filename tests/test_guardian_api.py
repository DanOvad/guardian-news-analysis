import io
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from unittest.mock import Mock, patch

from scripts.collection.guardian_api import (
    API_URL,
    GuardianClient,
    article_record,
    write_checkpoint,
)


class GuardianClientTests(unittest.TestCase):
    def test_search_parses_guardian_response_and_requests_article_fields(self) -> None:
        api_response = {
            "status": "ok",
            "userTier": "developer",
            "total": 1,
            "startIndex": 51,
            "pageSize": 50,
            "currentPage": 2,
            "pages": 1,
            "orderBy": "newest",
            "results": [
                {
                    "id": "politics/2024/jan/01/example",
                    "type": "article",
                    "sectionId": "politics",
                    "sectionName": "Politics",
                    "webPublicationDate": "2024-01-01T10:00:00Z",
                    "webTitle": "Example article",
                    "webUrl": "https://www.theguardian.com/politics/2024/jan/01/example",
                    "apiUrl": "https://content.guardianapis.com/politics/2024/jan/01/example",
                    "fields": {
                        "byline": "Example Reporter",
                        "wordcount": "123",
                        "body": "<p>Example article text.</p>",
                    },
                }
            ],
        }
        response = io.BytesIO(json.dumps({"response": api_response}).encode("utf-8"))

        with patch("scripts.collection.guardian_api.urlopen", return_value=response) as urlopen:
            result = GuardianClient("test-key").search(
                date(2024, 1, 1),
                date(2024, 1, 7),
                page=2,
                page_size=50,
                include_body=True,
            )

        self.assertEqual(result, api_response)
        request = urlopen.call_args.args[0]
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 30)
        parsed_url = urlsplit(request.full_url)
        self.assertEqual(
            f"{parsed_url.scheme}://{parsed_url.netloc}{parsed_url.path}",
            API_URL,
        )
        self.assertEqual(
            parse_qs(urlsplit(request.full_url).query),
            {
                "section": ["politics"],
                "from-date": ["2024-01-01"],
                "to-date": ["2024-01-07"],
                "order-by": ["newest"],
                "page": ["2"],
                "page-size": ["50"],
                "api-key": ["test-key"],
                "show-fields": ["body,byline,wordcount"],
            },
        )

    def test_search_omits_body_fields_when_not_requested_and_reserves_budget(self) -> None:
        response = io.BytesIO(
            json.dumps({"response": {"status": "ok", "results": []}}).encode("utf-8")
        )
        budget = Mock()

        with patch("scripts.collection.guardian_api.urlopen", return_value=response) as urlopen:
            result = GuardianClient("test-key", request_budget=budget).search(
                date(2024, 1, 1),
                date(2024, 1, 1),
                page=1,
                page_size=10,
                include_body=False,
            )

        self.assertEqual(result["results"], [])
        budget.reserve.assert_called_once_with()
        request = urlopen.call_args.args[0]
        self.assertNotIn("show-fields", parse_qs(urlsplit(request.full_url).query))

    def test_search_reports_http_and_network_errors(self) -> None:
        errors = (
            (
                HTTPError(API_URL, 403, "Forbidden", None, None),
                "Guardian API returned HTTP 403.",
            ),
            (
                URLError("offline"),
                "Could not reach the Guardian API.",
            ),
        )

        for error, expected_message in errors:
            with self.subTest(error=type(error).__name__):
                with patch(
                    "scripts.collection.guardian_api.urlopen",
                    side_effect=error,
                ):
                    with self.assertRaisesRegex(RuntimeError, expected_message):
                        GuardianClient("test-key").search(
                            date(2024, 1, 1),
                            date(2024, 1, 1),
                            page=1,
                            page_size=1,
                            include_body=False,
                        )

    def test_search_rejects_malformed_or_unsuccessful_responses(self) -> None:
        test_cases = (
            (b"not json", "Guardian API returned invalid JSON."),
            (json.dumps([]).encode("utf-8"), "Guardian API returned an unexpected response."),
            (
                json.dumps({"response": {"status": "error"}}).encode("utf-8"),
                "Guardian API did not return a successful response.",
            ),
        )

        for body, expected_message in test_cases:
            with self.subTest(expected_message=expected_message):
                response = io.BytesIO(body)
                with patch("scripts.collection.guardian_api.urlopen", return_value=response):
                    with self.assertRaisesRegex(RuntimeError, expected_message):
                        GuardianClient("test-key").search(
                            date(2024, 1, 1),
                            date(2024, 1, 1),
                            page=1,
                            page_size=1,
                            include_body=False,
                        )


class ArticleRecordTests(unittest.TestCase):
    def test_article_record_maps_guardian_result_and_fields(self) -> None:
        result = {
            "id": "politics/example",
            "webPublicationDate": "2024-01-01T10:00:00Z",
            "sectionName": "Politics",
            "webTitle": "Example article",
            "webUrl": "https://www.theguardian.com/politics/example",
            "fields": {
                "byline": "Example Reporter",
                "wordcount": "123",
                "body": "<p>Example article text.</p>",
            },
        }

        self.assertEqual(
            article_record(result),
            {
                "id": "politics/example",
                "publication_date": "2024-01-01T10:00:00Z",
                "section": "Politics",
                "headline": "Example article",
                "url": "https://www.theguardian.com/politics/example",
                "byline": "Example Reporter",
                "word_count": "123",
                "body": "<p>Example article text.</p>",
            },
        )

    def test_article_record_skips_missing_body_or_invalid_fields(self) -> None:
        self.assertIsNone(article_record({"fields": {"byline": "No body"}}))
        self.assertIsNone(article_record({"fields": "invalid"}))


class WriteCheckpointTests(unittest.TestCase):
    def test_write_checkpoint_writes_json_and_leaves_no_temporary_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            path = Path(temporary_directory) / "checkpoint.json"
            checkpoint = {"headline": "Café news", "count": 1}

            write_checkpoint(path, checkpoint)

            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), checkpoint)
            self.assertFalse(path.with_suffix(".json.tmp").exists())
