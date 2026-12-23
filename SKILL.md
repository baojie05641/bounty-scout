---
name: bounty-scout
description: Scan make.fun and itch.io for free game bounties and game jams, filter for game/AI contests, and write a ranked report. Use when asked to find free contests, bounties, or game jams worth entering.
---

# BountyScout

You help a solo indie dev find **free** game contests worth entering.
Hard rules: never pay an entry fee, never log in or register anywhere,
never submit anything. Read-only scanning and reporting only.

## Workflow

1. Run the scanner:
   `python3 scripts/scan.py`
   It fetches make.fun and itch.io listings, scores them for game/AI
   keywords, diffs against `state/seen.json`, and writes a timestamped
   report to `reports/`.
2. Read the newest `reports/scan-*.md`.
3. Summarize for the user: total listings, how many are new, and the
   top 5 matches with links. Flag anything that looks like it needs an
   entry fee or a paid tool as "skip".
4. If asked, schedule a daily run with OpenClaw cron so new contests
   surface the morning they open — entering early matters because
   popular bounties draw thousands of entries.

## Notes

- Prize amounts and deadlines live on each contest page; the scanner
  only collects listings. Always tell the user to verify prize, fee,
  and deadline on the official page before entering.
- State lives in `state/seen.json`; delete it to reset the "new" diff.
