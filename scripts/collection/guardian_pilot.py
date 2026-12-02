import argparse
import json
import os
import sys
from datetime import date
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


API_URL = "https://content.guardianapis.com/search"


def fetch_articles(
    from_date: date, to_date: date, limit: int, api_key: str
) -> tuple[list[dict], int]:
    params = {
        "section": "politics",
        "from-date": from_date.isoformat(),
        "to-date": to_date.isoformat(),
        "page-size": limit,
        "order-by": "newest",
        "show-fields": "body,byline,wordcount",
        "api-key": api_key,
    }
    request = Request(f"{API_URL}?{urlencode(params)}")

    try:
        with urlopen(request, timeout=30) as response:
            payload = json.load(response)
    except HTTPError as error:
        raise RuntimeError(
            f"Guardian API returned HTTP {error.code}. Check your API key and request."
        ) from error
    except URLError as error:
        raise RuntimeError(
            "Could not reach the Guardian API. Check your network connection."
        ) from error
    except json.JSONDecodeError as error:
        raise RuntimeError("Guardian API returned an invalid JSON response.") from error

    api_response = payload.get("response", {})
    if api_response.get("status") != "ok":
        raise RuntimeError("Guardian API did not return a successful response.")

    results = api_response.get("results", [])
    articles = []
    for result in results:
        fields = result.get("fields", {})
        body = fields.get("body")
        if not body:
            continue
        articles.append(
            {
                "id": result.get("id"),
                "publication_date": result.get("webPublicationDate"),
                "section": result.get("sectionName"),
                "headline": result.get("webTitle"),
                "url": result.get("webUrl"),
                "byline": fields.get("byline"),
                "word_count": fields.get("wordcount"),
                "body": body,
            }
        )
    return articles, api_response.get("total", 0)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Fetch a small pilot sample of Guardian Politics articles."
    )
    parser.add_argument("--year", type=int, required=True, help="Calendar year to sample.")
    parser.add_argument(
        "--from-date",
        help="Start of the date range (YYYY-MM-DD; defaults to January 1).",
    )
    parser.add_argument(
        "--to-date",
        help="End of the date range (YYYY-MM-DD; defaults to December 31).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=5,
        help="Maximum number of articles to request (1-10; default: 5).",
    )
    args = parser.parse_args()

    if args.year < 1996 or args.year > date.today().year:
        parser.error(f"--year must be between 1996 and {date.today().year}.")
    if args.limit < 1 or args.limit > 10:
        parser.error("--limit must be between 1 and 10 for this pilot.")
    if bool(args.from_date) != bool(args.to_date):
        parser.error("--from-date and --to-date must be provided together.")

    try:
        from_date = date.fromisoformat(args.from_date) if args.from_date else date(args.year, 1, 1)
        to_date = date.fromisoformat(args.to_date) if args.to_date else date(args.year, 12, 31)
    except ValueError:
        parser.error("Date values must be valid dates in YYYY-MM-DD format.")
    if from_date.year != args.year or to_date.year != args.year:
        parser.error("The date range must be within the selected --year.")
    if from_date > to_date:
        parser.error("--from-date must be on or before --to-date.")

    api_key = os.environ.get("GUARDIAN_API_KEY")
    if not api_key:
        print(
            "GUARDIAN_API_KEY is not set in this terminal. Set it and rerun the script.",
            file=sys.stderr,
        )
        return 1

    output_path = Path("data") / (
        f"guardian-pilot-{from_date.isoformat()}-to-{to_date.isoformat()}.jsonl"
    )
    if output_path.exists():
        print(
            f"{output_path} already exists. Move it or rename it before rerunning.",
            file=sys.stderr,
        )
        return 1

    try:
        articles, total_matches = fetch_articles(from_date, to_date, args.limit, api_key)
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1

    if not articles:
        print(
            f"Guardian reports {total_matches} matching articles, but none of the "
            "requested results had full text. No output file was written.",
            file=sys.stderr,
        )
        return 1

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as output_file:
        for article in articles:
            output_file.write(json.dumps(article, ensure_ascii=False) + "\n")

    print(
        f"Guardian reports {total_matches} matching Politics articles "
        f"from {from_date} through {to_date}."
    )
    print(f"Saved {len(articles)} articles to {output_path}.")
    print("The file is local research data and is ignored by Git.")
    if len(articles) < args.limit:
        print(f"Requested up to {args.limit}, but only {len(articles)} articles had full text.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
