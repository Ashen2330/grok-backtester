#!/usr/bin/env python3
"""Build an event CSV from X posts.

The token is read from the environment variable ``X_BEARER_TOKEN`` and is
sent only to ``https://api.x.com``. It is never written to the CSV, to the
log, or taken from the command line. The Streamlit app does not call this
script and does not call X.

Example (the username and the dates are yours; nothing here is a real download)::

    export X_BEARER_TOKEN="paste-your-token-here"
    python scripts/fetch_x_events.py \\
        --user USERNAME \\
        --min-views 100000000 \\
        --start 2024-01-01 \\
        --end 2024-12-31 \\
        --out data/events/USERNAME.csv

Posts at or above the view (impression) count are kept. Posts with no
impression count are skipped and counted in the summary. Retweets are
left out unless you pass ``--include-retweets``. The CSV columns are
``date``, ``label``, and ``value``, which is the shape described in
``data/events/README.md``. ``date`` is the post time as X returned it,
in UTC.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone


API = "https://api.x.com/2"
MAX_PAGES = 50
_DATE = "%Y-%m-%d"


class ScriptError(Exception):
    """A failure the command can print. The message has already had the token removed."""


def main(argv: list[str] | None = None, opener=None) -> int:
    parser = argparse.ArgumentParser(
        description="Write a grok-backtester event CSV from X posts at or above a view count.",
    )
    parser.add_argument("--user", required=True, help="X username, without @.")
    parser.add_argument("--min-views", required=True, type=int, help="Keep posts with at least this many impressions.")
    parser.add_argument("--start", required=True, help="First day, YYYY-MM-DD, inclusive. Interpreted in UTC.")
    parser.add_argument("--end", required=True, help="Last day, YYYY-MM-DD, inclusive. Interpreted in UTC.")
    parser.add_argument("--out", required=True, help="CSV path to write. Parent folders are created.")
    parser.add_argument(
        "--include-retweets",
        action="store_true",
        help="Include retweets. The default leaves them out.",
    )
    parser.add_argument(
        "--exclude-replies",
        action="store_true",
        help="Leave out replies. The default keeps them.",
    )
    args = parser.parse_args(argv)
    token = os.environ.get("X_BEARER_TOKEN", "").strip()
    if not token:
        print("Set X_BEARER_TOKEN in the environment. Do not pass the token on the command line.", file=sys.stderr)
        return 2
    try:
        username = _username(args.user)
        if args.min_views < 1:
            raise ScriptError("--min-views has to be at least 1.")
        start, end = _window(args.start, args.end)
        exclude = _exclude(include_retweets=args.include_retweets, exclude_replies=args.exclude_replies)
        posts = fetch_posts(
            username,
            token,
            start_time=start,
            end_time=end,
            exclude=exclude,
            opener=opener or urllib.request.build_opener(),
        )
        rows, missing = posts_to_rows(posts, args.min_views)
        write_csv(args.out, rows)
    except ScriptError as exc:
        print(_scrub(str(exc), token), file=sys.stderr)
        return 1
    print(
        f"Wrote {len(rows)} event(s) to {args.out}. "
        f"Skipped {missing} post(s) with no impression count."
    )
    return 0


def fetch_posts(username: str, token: str, *, start_time: str, end_time: str, exclude: str, opener) -> list[dict]:
    """Download the user's posts in the window. The token stays in the request header."""
    user_id = _user_id(username, token, opener)
    posts: list[dict] = []
    page_token = ""
    for _ in range(MAX_PAGES):
        params = {
            "max_results": 100,
            "tweet.fields": "created_at,public_metrics,text",
            "start_time": start_time,
            "end_time": end_time,
        }
        if exclude:
            params["exclude"] = exclude
        if page_token:
            params["pagination_token"] = page_token
        payload = _get(f"{API}/users/{urllib.parse.quote(user_id)}/tweets", token, params, opener)
        posts.extend(payload.get("data") or [])
        page_token = str((payload.get("meta") or {}).get("next_token") or "")
        if not page_token:
            return posts
    raise ScriptError(f"Stopped after {MAX_PAGES} pages so a run cannot loop forever.")


def posts_to_rows(posts: list[dict], min_views: int) -> tuple[list[dict], int]:
    """Keep posts whose impression count is at least ``min_views``.

    Returns the CSV rows and how many posts had no impression count.
    The view count is not invented when X omits it.
    """
    rows: list[dict] = []
    missing = 0
    for post in posts:
        metrics = post.get("public_metrics") or {}
        impressions = metrics.get("impression_count")
        created = post.get("created_at")
        if impressions is None or not created:
            missing += 1
            continue
        try:
            views = int(impressions)
        except (TypeError, ValueError):
            missing += 1
            continue
        if views < min_views:
            continue
        text = " ".join(str(post.get("text") or "").split())
        if len(text) > 160:
            text = text[:157] + "..."
        rows.append({"date": str(created), "label": text, "value": views})
    rows.sort(key=lambda row: row["date"])
    return rows, missing


def write_csv(path: str, rows: list[dict]) -> None:
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["date", "label", "value"], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _user_id(username: str, token: str, opener) -> str:
    payload = _get(
        f"{API}/users/by/username/{urllib.parse.quote(username)}",
        token,
        {"user.fields": "id,username"},
        opener,
    )
    user_id = str((payload.get("data") or {}).get("id") or "")
    if not user_id:
        raise ScriptError(f"X did not return a user id for {username}.")
    return user_id


def _get(url: str, token: str, params: dict, opener) -> dict:
    query = urllib.parse.urlencode({key: value for key, value in params.items() if value not in ("", None)})
    request = urllib.request.Request(
        f"{url}?{query}" if query else url,
        headers={
            "Authorization": f"Bearer {token}",
            "User-Agent": "grok-backtester-fetch-x-events",
        },
    )
    try:
        with opener.open(request, timeout=30) as response:
            body = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise ScriptError(f"X returned HTTP {exc.code}. {_scrub(detail, token)}") from exc
    except urllib.error.URLError as exc:
        raise ScriptError(f"Could not reach X. {_scrub(str(exc.reason), token)}") from exc
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ScriptError("X did not return JSON.") from exc
    if not isinstance(payload, dict):
        raise ScriptError("X did not return a JSON object.")
    if payload.get("errors") and not payload.get("data"):
        raise ScriptError("X refused that request.")
    return payload


def _username(value: str) -> str:
    text = value.strip().lstrip("@")
    if not text or len(text) > 15 or not all(character.isalnum() or character == "_" for character in text):
        raise ScriptError("The username should be the X handle, without @, letters, digits, and underscores only.")
    return text


def _window(start: str, end: str) -> tuple[str, str]:
    try:
        start_day = datetime.strptime(start, _DATE).replace(tzinfo=timezone.utc)
        end_day = datetime.strptime(end, _DATE).replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise ScriptError("Dates have to be YYYY-MM-DD.") from exc
    if end_day < start_day:
        raise ScriptError("The end date has to be on or after the start date.")
    # X treats end_time as exclusive. The user's end date is inclusive.
    exclusive = end_day + timedelta(days=1)
    return (
        start_day.strftime("%Y-%m-%dT%H:%M:%SZ"),
        exclusive.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def _exclude(*, include_retweets: bool, exclude_replies: bool) -> str:
    parts = []
    if not include_retweets:
        parts.append("retweets")
    if exclude_replies:
        parts.append("replies")
    return ",".join(parts)


def _scrub(text: str, token: str) -> str:
    if token:
        text = text.replace(token, "[redacted]")
    if len(text) > 400:
        text = text[:400] + "…"
    return text


if __name__ == "__main__":
    raise SystemExit(main())
