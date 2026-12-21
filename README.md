# Austin Creek (Cazadero) text alerts

Texts you the level of **Austin Creek near Cazadero** (NOAA gauge [AUSC1](https://water.noaa.gov/gauges/AUSC1)):

- **Daily report** at about 7:00 AM Pacific, every day.
- **A separate alert** when the creek rises into a higher flood category, plus an all-clear text when it drops back below the 10ft mark.

| Category | Stage |
|---|---|
| 10ft mark (custom) | 10 ft |
| Action | 18.5 ft |
| Minor Flooding | 21 ft |
| Moderate Flooding | 27 ft |
| Major Flooding | 32 ft |

**Early warning from the river forecast.** Austin Creek has no NOAA forecast, but the Russian River at Guerneville ([GUEC1](https://water.noaa.gov/gauges/GUEC1)) does, and Austin Creek's storm peaks track it closely, usually about a day ahead of the river. You get a separate heads-up text when NOAA's forecast crest at Guerneville reaches:

| Guerneville forecast crest | Text | What past storms (2009–2026) showed |
|---|---|---|
| 22 ft | Heads-up | About a 75% chance Austin Creek tops 10 ft |
| 32 ft (Guerneville flood stage) | Strong warning | Austin Creek topped 12 ft every time, and 15 ft 9 times in 10 |

Each of these goes out once per storm. They reset once the forecast and the river both drop below 20 ft. The daily report also shows the Guerneville forecast crest whenever it's 15 ft or higher. The river forecast can miss storms that mostly hit the coast, so the live Austin Creek alerts above still matter.

It runs free on GitHub's servers every 15 minutes, so it works whether your computer is on or not. Texts go through Textbelt.

## Setup (about 10 minutes)

1. **Get a Textbelt key.** Buy credit at https://textbelt.com (about 30 texts a month for the daily reports, plus any alerts). Copy the key.
2. **Create a GitHub repo.** At https://github.com/new, make a **public** repo (private repos run out of free minutes) (e.g. `austin-creek-alerts`). Upload every file in this folder, including the hidden `.github/workflows/creek-alert.yml` (or drag the whole folder into "uploading an existing file").
3. **Add your secrets.** In the repo go to **Settings → Secrets and variables → Actions → New repository secret** and add:
   - `ALERT_PHONE`: your cell number, e.g. `4155551234`. For several people, separate the numbers with commas: `4155551234, 7075559876`
   - `TEXTBELT_KEY`: the key from step 1
4. **Test it.** Go to the **Actions** tab, enable workflows if asked, click **Austin Creek alerts → Run workflow**. After 7 AM you'll get today's report right away; before 7 AM, the first one arrives at 7. The run log shows the current reading either way.

## Changing things

- **Report time:** change `DAILY_HOUR: "7"` in `.github/workflows/creek-alert.yml` (24-hour clock, Pacific).
- **Thresholds:** edit `CATEGORIES` at the top of `creek_alert.py`.
- **River-forecast triggers:** edit `GUERNEVILLE_TRIGGERS` at the top of `creek_alert.py` (for example, change 22 to 24 for fewer, more certain heads-ups).
- **Add or remove people:** edit the `ALERT_PHONE` secret (Settings → Secrets and variables → Actions). Each text counts against your Textbelt credit once per number.
- **Pause:** Actions tab → the workflow → "..." → Disable workflow.

## Why the repo is public

Private repos get 2,000 free Actions minutes a month, and every run is billed as at least 1 minute, so checks every 15 minutes (~3,000 runs/month) ran out and GitHub blocked all runs (Dec 2026). Public repos have unlimited free minutes. Phone numbers and the Textbelt key are repository secrets and are never shown publicly. Author emails in the history were switched to GitHub's noreply address before it went public.

## Timing (cron-job.org)

GitHub's own schedule skipped runs, so it's turned off. A cron-job.org job ("Austin Creek alerts", every 15 min) starts each run instead: POST to `https://api.github.com/repos/dothescience0/Austin-creek-alerts/actions/workflows/creek-alert.yml/dispatches` with body `{"ref":"main"}` and headers `Authorization: Bearer <fine-grained token, Actions read/write on this repo>` and `Accept: application/vnd.github+json`. If runs stop, check whether that token has expired.

## Notes

- The morning text usually lands between 7:00 and 7:15.
- If NOAA is down at report time, you still get a text saying the data was unavailable. You won't just get silence.
- You'll get a heads-up text when your Textbelt credit drops to 20, 10, and 5 texts.
