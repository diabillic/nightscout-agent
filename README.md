# nightscout-agent

Reads a [Nightscout](https://nightscout.github.io/) site (read-only) and posts to Discord:

- **Every morning** at `REPORT_HOUR` (default 07:00): yesterday's glucose, with *when* the highs and lows
  happened.
- **On Mondays**, also last week (Monday to Sunday), with the patterns that repeat across days.
- **On the 1st**, also last month, week by week.
- **When readings stop:** one message when the newest reading is more than `STALE_MINUTES` (default 30) old,
  with the likely reason when the pump's status shows one, and one message when readings are back.

The reports are built by fixed rules. They describe what happened and never suggest changing doses or
settings. No data goes anywhere but your Discord.

## The reports

Days run midnight to midnight in `TIMEZONE` (default `America/New_York`), split into overnight (12–6 AM),
morning (6 AM–12 PM), afternoon (12–6 PM) and evening (6 PM–12 AM). Times are in 12-hour format. Ranges come from the site's own settings (target
bottom and top, and its low and high alarm lines).

```
🩸 Mon Nov 30 · 78% in range (7-day avg 74%)

⏰ When it happened
Overnight 12–6 AM · avg 112 · 96% in range · low 3:10–3:40 AM (lowest 61)
Morning 6 AM–12 PM · avg 141 · 88% in range
Afternoon 12–6 PM · avg 150 · 80% in range
Evening 6 PM–12 AM · avg 196 · 52% in range · high 7:40–10:15 PM (peak 284)

📉 Lows
3:10–3:40 AM · 30 min · lowest 61

📈 Highs
7:40–10:15 PM · 2 h 35 min · peak 284

📊 Scorecard
In range 78% · below 70 2% (under 55 0%) · above 180 20% (over 260 3%)
Average 148 · estimated A1c 6.9% · variability (CV) 31% · sensor data 97%

💉 Insulin
42 auto-corrections, 11.6 U · 3 boluses, 4.5 U · 2 carb entries, 45 g
```

- **Low:** under the target bottom for at least 15 minutes. **High:** over the target top for at least
  2 hours, or over the high alarm line at all. A gap of more than 15 minutes between readings ends one.
- **Estimated A1c** is the GMI (3.31 + 0.02392 × average). **Variability** is the coefficient of variation.
  **Sensor data** is the share of 5-minute readings the day could hold.
- **Auto-corrections** are correction boluses the pump marks `AUTOCORRECTION`. Every other bolus counts as a
  bolus. Temp basals aren't totalled.
- **Weekly and monthly reports** compare each number with the period before and list repeating patterns:
  lows in the same part of the day on 2 or more days, highs there on half the days or more, and a part of the
  day whose time in range is 15 points or more below the period's.

A new deployment sends its first reports at the next `REPORT_HOUR`. If Nightscout can't be reached then, the
reports go out at the first check that works.

## The token

Use a **read-only** token, never `API_SECRET`: in Nightscout, *Admin Tools → Subjects → Add new Subject* with
the role `readable`, and copy its access token.

## Bus tools

| Tool | What it does |
|---|---|
| `nightscout_status` | The latest reading with its trend and age, whether readings are stale, the site's thresholds, and the last reports (read-only) |
| `agent_status`, `agent_last_diagnosis` | The agent's revision, uptime and open problems (read-only) |
| `agent_run_check` | Posts yesterday's daily report now (read-only: the agent never changes anything) |

## Doing a run by hand

```bash
docker exec nightscout-agent python -m nightscout_agent check          # prints yesterday's report, sends nothing
docker exec nightscout-agent touch /var/lib/nightscout-agent/run-now   # posts it, within a minute
```

## Deployment

Every push to `main` runs the tests, then deploys to the Docker host with `agent-deploy`, a small root-owned
script that builds the image and replaces the container. To run it elsewhere, build the `Dockerfile` and pass the
settings in `.env.example`. State (which reports went out, an ongoing outage, unsent messages) is in the
`nightscout-agent-data` volume.

### Secrets and variables

| Kind | Name | |
|---|---|---|
| variable | `NIGHTSCOUT_URL` | Required. The site, e.g. `https://example.nightscout.site` |
| secret | `NIGHTSCOUT_TOKEN` | Required. A read-only access token |
| secret | `NOTIFY_URLS` | Required. Discord webhook or Apprise URLs |
| secret | `AGENT_BUS_TOKEN` | Bearer token for the agent bus; empty turns it off |
| secret | `APPROVAL_NOTIFY_URLS` | Audit channel for the bus |
| variable | `AGENT_HOST` | Docker host to deploy to; empty means no deploy |
| variable | `PRIORITY` | `high` or `low`: which runner deploys |
| variable | `BUS_HOST_PORT` | Host port for the bus |
| variable | `REPORT_HOUR`, `STALE_MINUTES`, `CHECK_MINUTES`, `TIMEZONE`, `AGENT_BUS_PORT`, `APPROVAL_MODE` | Optional; see `.env.example` |
