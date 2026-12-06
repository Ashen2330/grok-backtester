# Event CSV

This folder is where a list of outside events lives. The Streamlit app reads a file you upload, dates you paste, or the example file below. It does not download posts.

## Examples

Both files come from one scan of about 11,000 original @elonmusk posts, from 8 January 2025 through 6 December 2026. The Event dates page can load either file.

**Coverage still has small gaps.** The scan missed mainly 1–8 January 2025, 31 January–19 February 2025, and 28 February–8 March 2025, plus scattered overnight hours. A post in one of those gaps is not in either file.

`elon_musk_100m_views.csv` is 72 posts that each passed 100 million views, from 16 January 2025 through 9 October 2026.

`elon_musk_50m_views.csv` is 1,027 posts that each passed 50 million views, from 9 January 2025 through 11 November 2026. It includes the 100 million posts.

`scripts/fetch_x_events.py` can write a file in this shape from X. It reads `X_BEARER_TOKEN` from the environment. Do not commit that token. A CSV of post times is safe to commit if you want the dates in the repo. The token is not.

## Columns

| Column | Required | Meaning |
| --- | --- | --- |
| `date` | yes | A calendar date `YYYY-MM-DD`, or a timestamp. Other accepted headers: `timestamp`, `timestamp_utc`, `datetime`, `time`, `created_at`, `event_time`. |
| `label` | no | Short text shown on the chart and in the trade table. Other accepted headers: `text`, `name`, `title`. |
| `value` | no | A number, for example an impression count. Other accepted headers: `views`, `impressions`, `impression_count`. |
| `timezone` | no | Used only when `date` has no offset. An IANA name such as `America/New_York`, `US/Eastern`, or `Asia/Taipei`. |

A timestamp with `Z` or an offset (`-05:00`) is that moment. A timestamp with no offset and no `timezone` column is UTC. A bare date is midnight UTC on that date.

Midnight UTC is still before the cash open in New York and in Taipei, so a trading-day date enters that session. The app then converts the moment to US/Eastern (`America/New_York`) for a US ticker and to `Asia/Taipei` for `.TW` and `.TWO`, and buys the first session open strictly after it. The full rule is in the README section "Event-driven backtests".

The app keeps at most 5,000 events. The same timestamp is kept once.

## Shape

The two rows below show the columns. They are not real posts and they are not data the app loads on its own.

```csv
date,label,value
2099-01-02T15:00:00Z,example label not a real post,100000000
2099-01-03,date only,
```

A line you paste into the app is the same three fields without a header:

```text
2099-01-02T15:00:00Z, example label not a real post, 100000000
2099-01-03
```
