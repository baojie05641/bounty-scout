# BountyScout 🦞

An OpenClaw skill + scanner that finds **free** game bounties and game
jams worth entering, so a solo indie dev never misses the morning a
contest opens.

Built for the [OpenClaw Challenge: Round 2](https://dev.to/challenges/openclaw-2026-12-16)
(Workshop Wonders track).

## Why

Popular AI game bounties draw thousands of entries within a day.
Checking make.fun and itch.io by hand every morning is exactly the
kind of recurring chore an agent should own. BountyScout scans both,
scores listings for game/AI relevance, remembers what it has already
seen, and reports only what's new.

## How it works

1. `scripts/scan.py` (stdlib-only Python) fetches make.fun and
   itch.io/jams listings — read-only, no login, no entry fees.
2. Listings are keyword-scored (game / jam / AI / browser …) and
   adult-content jams are filtered out.
3. `state/seen.json` tracks previously seen URLs, so each run flags
   only new opportunities.
4. A timestamped Markdown + JSON report lands in `reports/`.
5. The OpenClaw agent runs the scan via its exec tool, reads the
   report, and summarizes the top matches. Schedule it daily with
   OpenClaw cron for a morning briefing.

## Run it

```bash
python3 scripts/scan.py
```

## Use with OpenClaw

Copy this folder into your OpenClaw workspace skills directory, then
ask: *"Scan for free game contests worth entering."* The agent follows
`SKILL.md`: run scanner → read report → summarize top 5 → flag
anything with an entry fee as skip.

Runs fully local and free: OpenClaw + a local Ollama model, no API
keys, no paid services.

## Safety rules baked in

- Read-only: never logs in, registers, submits, or pays anything.
- Prize/deadline/fee must be verified on the official contest page
  before entering — the scanner only collects listings.

MIT License.

## Traced agent (Sentry Agent Tracing)

`agent.py` wraps the scanner in a small tool-calling agent
(local Ollama `qwen2.5:3b`) instrumented with Sentry Agent Tracing
(manual `gen_ai` spans: `invoke_agent` → `chat` → `execute_tool` →
`chat`, with real Ollama token counts).

```bash
pip install -r requirements.txt
export SENTRY_DSN=<your-dsn>   # optional; without it, runs locally
python3 agent.py --mode naive  # v1: full scan JSON into context
python3 agent.py --mode fixed  # v2: compact top-15 shortlist
```

See `trace-results.md` for the naive-vs-fixed comparison that the
traces exposed.
