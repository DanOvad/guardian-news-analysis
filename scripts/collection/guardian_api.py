import json
import time
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


API_URL = "https://content.guardianapis.com/search"
MIN_REQUEST_INTERVAL = 1.05


class RequestBudgetExceeded(RuntimeError):
    pass


class DailyRequestBudget:
    def __init__(self, path: Path, limit: int) -> None:
        if limit < 1:
            raise ValueError("Request budget limit must be positive.")
        self.path = path
        self.limit = limit
        self.day = datetime.now(timezone.utc).date().isoformat()
        self.used = self._load_count()

    def _load_count(self) -> int:
        if not self.path.exists():
            return 0
        try:
            state = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            raise RuntimeError(f"Could not read request budget file: {self.path}") from None
        if not isinstance(state, dict):
            raise RuntimeError(f"Request budget file has an invalid format: {self.path}")
        if state.get("utc_date") != self.day:
            return 0
        used = state.get("requests_used")
        if not isinstance(used, int) or used < 0:
            raise RuntimeError(f"Request count is invalid in {self.path}")
        if used > self.limit:
            raise RuntimeError(
                f"Request budget file records {used} requests, above the configured "
                f"limit of {self.limit}. Increase --daily-request-limit only if you "
                "have confirmed sufficient API quota remains."
            )
        return used

    @property
    def remaining(self) -> int:
        return self.limit - self.used

    def reserve(self) -> None:
        if self.used >= self.limit:
            raise RequestBudgetExceeded(
                f"Daily request budget of {self.limit} has been reached."
            )
        next_used = self.used + 1
        write_checkpoint(
            self.path,
            {"utc_date": self.day, "requests_used": next_used, "limit": self.limit},
        )
        self.used = next_used


class GuardianClient:
    def __init__(
        self,
        api_key: str,
        request_budget: DailyRequestBudget | None = None,
    ) -> None:
        self.api_key = api_key
        self.request_budget = request_budget
        self.last_request_at: float | None = None

    def search(
        self,
        from_date: date,
        to_date: date,
        page: int,
        page_size: int,
        include_body: bool,
    ) -> dict:
        if self.last_request_at is not None:
            elapsed = time.monotonic() - self.last_request_at
            if elapsed < MIN_REQUEST_INTERVAL:
                time.sleep(MIN_REQUEST_INTERVAL - elapsed)

        params = {
            "section": "politics",
            "from-date": from_date.isoformat(),
            "to-date": to_date.isoformat(),
            "order-by": "newest",
            "page": page,
            "page-size": page_size,
            "api-key": self.api_key,
        }
        if include_body:
            params["show-fields"] = "body,byline,wordcount"

        request = Request(f"{API_URL}?{urlencode(params)}")
        if self.request_budget is not None:
            self.request_budget.reserve()
        try:
            with urlopen(request, timeout=30) as response:
                payload = json.load(response)
        except HTTPError as error:
            raise RuntimeError(
                f"Guardian API returned HTTP {error.code}. Check the key and request."
            ) from None
        except URLError:
            raise RuntimeError("Could not reach the Guardian API. Check the network.") from None
        except json.JSONDecodeError:
            raise RuntimeError("Guardian API returned invalid JSON.") from None
        finally:
            self.last_request_at = time.monotonic()

        if not isinstance(payload, dict):
            raise RuntimeError("Guardian API returned an unexpected response.")
        api_response = payload.get("response", {})
        if not isinstance(api_response, dict) or api_response.get("status") != "ok":
            raise RuntimeError("Guardian API did not return a successful response.")
        return api_response


def article_record(result: dict) -> dict | None:
    fields = result.get("fields", {})
    if not isinstance(fields, dict):
        return None
    body = fields.get("body")
    if not body:
        return None
    return {
        "id": result.get("id"),
        "publication_date": result.get("webPublicationDate"),
        "section": result.get("sectionName"),
        "headline": result.get("webTitle"),
        "url": result.get("webUrl"),
        "byline": fields.get("byline"),
        "word_count": fields.get("wordcount"),
        "body": body,
    }


def write_checkpoint(path: Path, checkpoint: dict) -> None:
    temporary_path = path.with_suffix(path.suffix + ".tmp")
    try:
        temporary_path.write_text(
            json.dumps(checkpoint, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary_path.replace(path)
    except OSError as error:
        raise RuntimeError(f"Could not write checkpoint {path}: {error}") from None
