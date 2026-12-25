# Sentry trace comparison: naive vs fixed (2026-12-25)

Same task, same local model (Ollama `qwen2.5:3b`), same live data
(make.fun + itch.io/jams). Traces sent to Sentry with manual
`gen_ai` spans; token counts are Ollama's own
`prompt_eval_count` / `eval_count`.

| | naive (v1) | fixed (v2) |
|---|---|---|
| Listings scanned | 792 | 794 |
| Tool result size | 106,196 chars | 1,496 chars |
| Deciding chat input tokens | 2,050 | 856 |
| Total input tokens | 2,318 | 1,124 |
| Output tokens | 222 | 270 |
| Wall time | 212.3 s | 87.4 s |
| Answer | non-answer about "humorous text-based challenges" | correct top 5 with links |
| Conversation | `bountyscout-naive-1798200074` | `bountyscout-fixed-1798200349` |
| Trace ID | `4795a6f79f7b434682160305c88d240f` | `e1bddd772e5b4842a430b5c54bd2d5bf` |

## What went wrong in v1

The scan tool returned every listing as one JSON blob
(106,196 chars ≈ 26k tokens) into the model's context. The
deciding `chat` span shows only 2,050 input tokens were actually
evaluated: the prompt was silently truncated to the default
context window, so the model mostly saw an arbitrary slice of
make.fun listings and answered a question nobody asked, after
147.7 s of CPU. The mismatch between the tool span's
`app.tool_result_chars` (106,196) and the chat span's
`gen_ai.usage.input_tokens` (2,050) is the smoking gun — invisible
without tracing, obvious with it.

A second bug: naive substring keyword scoring matched "ai"
inside "against" / "main" / "domain", producing 46 false
positives in the earlier local run.

## The fix

The harness already ranks listings, so the tool now returns only
a compact top-15 shortlist (1,496 chars) and scoring uses word
boundaries. Result: half the input tokens, 2.4× faster wall
time, and a correct top 5. Local model, so cost is $0 either
way — the waste was time and a useless answer.
