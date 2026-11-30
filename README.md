# IntentRadar — B2B Buying-Intent & Pain-Point Scraper

IntentRadar monitors Hacker News and GitHub Issues in real time to surface public discussions showing explicit buying intent, tool-switching friction, or automation demand. Each matching thread or issue is scored from `0` to `100` using deterministic intent rules and engagement weighting, then delivered as structured JSON ready for CRM enrichment, outbound workflows, or Slack/webhook alerts.

## Why B2B Teams Use IntentRadar (Pay-per-Event Pricing)

Instead of paying recurring monthly seat fees for broad social-listening suites, IntentRadar is structured for **Pay-per-Event (PPE)** billing on Apify:

- **Pay only for delivered leads:** You are billed per qualified item pushed to the dataset—zero cost for empty scans or filtered noise.
- **Built-in noise control:** Use `minScore` and `strict` to gate output exclusively to high-signal prospects before an item ever enters your dataset.
- **Zero-ops data sources:** Pulls directly from public Hacker News Firebase API feeds (`askstories`, `showstories`, `newstories`) and the GitHub Issues Search API without proxy overhead or headless browser compute burn.
- **Immediate SDR & founder workflow:** Every record includes the normalized intent score, matched signal tags (`willing_to_pay`, `looking_for_tool`, `alternative_to`, `pain_point`, `hire_build`), engagement count, source URL, and snippet.

### Suggested B2B Pay-per-Event Economics

| Event | What triggers it | Typical B2B use case |
| --- | --- | --- |
| Actor run start | Once per scheduled or webhook run | Daily/hourly keyword monitoring |
| Dataset item delivered | Each lead passing `keywords`, `minScore`, `strict`, and `maxItems` | Outbound lead feed into HubSpot, Clay, or Slack |

## Input Parameters

| Field | Type | Default | Description |
| --- | --- | --- | --- |
| `keywords` | `string[]` | `["ai", "automation", "saas", "tool", "script"]` | Keywords matched against thread titles, post text, and GitHub issue bodies. |
| `minScore` | `integer` | `15` | Minimum buying-intent score (`0–100`) required to include a lead. |
| `strict` | `boolean` | `false` | When `true`, keeps only leads matching at least one explicit buying-intent pattern. |
| `maxItems` | `integer` | `50` | Maximum number of leads returned, sorted by `score` and `engagement` descending. |

## Scoring Model (`0–100`)

- `willing_to_pay` (`+35`): mentions willingness to pay, budget, pricing, or paid tools.
- `hire_build` (`+30`): mentions hiring a developer/freelancer or needing a script/automation built.
- `looking_for_tool` (`+25`): asks for tool/app recommendations.
- `alternative_to` (`+22`): asks for alternatives, cheaper options, or migration paths.
- `pain_point` (`+18`): reports manual work, wasted time, broken workflows, or frustration.
- Engagement bonus (`+0` to `+15`): `min(15, engagement // 2)` when `engagement >= 5`, capped at `100` total.

## Example Output Item

```json
{
  "id": "hn:41234567",
  "source": "HackerNews",
  "title": "Looking for a tool to automate invoice parsing — willing to pay",
  "url": "https://news.ycombinator.com/item?id=41234567",
  "score": 84,
  "matched_signals": [
    "willing_to_pay",
    "looking_for_tool",
    "pain_point"
  ],
  "engagement": 12,
  "snippet": "Frustrated with manual work across spreadsheets every week.",
  "created_utc": "2026-11-30 18:00 UTC"
}
```

## Running Locally (Standalone Mode)

If the `apify` Python SDK is not installed (or `--standalone` is passed), `src/main.py` runs locally with standard-library Python, outputs valid JSON items to stdout, and saves `output/leads.json`:

```bash
python src/main.py --keywords saas automation scraper --min-score 15 --max-items 20
```

## Running Tests

```bash
python -m unittest discover -s tests -v
```
