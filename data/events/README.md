# Event CSV

This folder is where a list of outside events lives. The Streamlit app reads a file you upload or dates you paste. It does not download posts, and it does not ship a real event list. Add your own CSV when you have one.

`scripts/fetch_x_events.py` can write a file in this shape from X. It reads `X_BEARER_TOKEN` from the environment. Do not commit that token. A CSV of post times is safe to commit if you want the dates in the repo. The token is not.

## Columns

| Column | Required | Meaning |
| --- | --- | --- |
| `date` | yes | A calendar date `YYYY-MM-DD`, or a timestamp. Other accepted headers: `timestamp`, `datetime`, `time`, `created_at`, `event_time`. |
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
