#!/usr/bin/env python3
"""BountyScout agent, traced with Sentry Agent Tracing.

BountyScout is a small local agent that hunts free game bounties/jams:
it scans make.fun + itch.io/jams with a tool, then asks a local Ollama
model (qwen2.5:3b) to pick the contests worth entering. No API keys,
no paid services; the model runs on CPU.

Two modes, same task, same model, same live data:

  --mode naive   v1: the scan tool returns the full scan report JSON
                 (every listing) straight into the model's context,
                 and keyword scoring is naive substring matching.
  --mode fixed   v2: the tool pre-ranks and returns only a compact
                 top-15 shortlist; scoring uses word boundaries.

Instrumentation: sentry-sdk 3.x manual GenAI spans.
One run = one trace:
  invoke_agent BountyScout            gen_ai.invoke_agent
  ├── chat qwen2.5:3b                 gen_ai.chat
  ├── execute_tool scan_contests      gen_ai.execute_tool
  └── chat qwen2.5:3b                 gen_ai.chat

Token counts are the real numbers Ollama reports
(prompt_eval_count / eval_count), not estimates.

Set SENTRY_DSN to send traces to Sentry. Without it the agent still
runs and mirrors every span to outputs/trace-<mode>.jsonl.
"""
import argparse
import importlib.util
import json
import os
import re
import sys
import time
import urllib.request
from pathlib import Path

import sentry_sdk
from sentry_sdk import ai as sentry_ai

ROOT = Path(__file__).resolve().parent
MODEL = os.environ.get("BOUNTYSCOUT_MODEL", "qwen2.5:3b")
OLLAMA = os.environ.get("OLLAMA_HOST_URL", "http://127.0.0.1:11434")
AGENT_NAME = "BountyScout"

# Reuse the original BountyScout scanner (read-only listing fetcher).
_scan_path = ROOT / "scripts" / "scan.py"
if not _scan_path.exists():  # running from a sibling checkout
    _scan_path = (ROOT.parent / "openclaw-challenge" / "bounty-scout"
                  / "scripts" / "scan.py")
_spec = importlib.util.spec_from_file_location("bounty_scan", _scan_path)
scan = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scan)

SYSTEM = (
    "You are BountyScout, an agent that finds free game bounties and "
    "game jams worth entering. Use the scan_contests tool to get "
    "current listings, then recommend the top 5 for a solo indie dev "
    "who likes AI/browser games. For each: title, source, link, and "
    "a reason of at most 10 words. Be concise. Never invent listings "
    "or links; only use what "
    "the tool returned. Flag that prize/deadline must be verified on "
    "the official page before entering."
)

TOOLS = [{
    "type": "function",
    "function": {
        "name": "scan_contests",
        "description": "Scan make.fun and itch.io/jams for current free "
                       "game bounty / game jam listings.",
        "parameters": {
            "type": "object",
            "properties": {
                "source": {"type": "string",
                           "enum": ["all", "make.fun", "itch.io"]},
            },
            "required": ["source"],
        },
    },
}]


# ---------------------------------------------------------------- scoring
def score_naive(item):
    """v1 scoring: plain substring match (original scan.py behaviour).

    Bug: "ai" matches inside "against", "main", "domain", "aippy"...
    """
    t = (item["title"] + " " + item["url"]).lower()
    return sum(1 for k in scan.KEYWORDS if k in t)


def score_fixed(item):
    """v2 scoring: word-boundary match for every keyword."""
    t = (item["title"] + " " + item["url"]).lower()
    return sum(1 for k in scan.KEYWORDS
               if re.search(r"\b" + re.escape(k) + r"\b", t))


# ------------------------------------------------------------------- tool
def scan_contests(source, mode):
    """The agent's one tool. Returns (text_for_model, stats dict)."""
    items, errors = [], []
    targets = [("make.fun", "https://make.fun/", scan.scan_makefun),
               ("itch.io", "https://itch.io/jams", scan.scan_itch)]
    for name, url, fn in targets:
        if source not in ("all", name):
            continue
        try:
            items += fn(scan.fetch(url))
        except Exception as e:  # surfaced to the model + the span
            errors.append(f"{name}: {e}")
    items = [i for i in items
             if not any(x in (i["title"] + i["url"]).lower()
                        for x in scan.EXCLUDE)]
    scorer = score_naive if mode == "naive" else score_fixed
    for i in items:
        i["score"] = scorer(i)
    items.sort(key=lambda x: -x["score"])

    stats = {"listings_scanned": len(items), "errors": errors}
    if mode == "naive":
        # v1: hand the model the whole report, exactly as collected.
        text = json.dumps({"total": len(items), "items": items})
    else:
        # v2: the harness already ranked them; the model only needs
        # the shortlist, one compact line each.
        lines = [f"Scanned {len(items)} listings. Top 15 by relevance:"]
        lines += [f"{n}. score={i['score']} [{i['source']}] "
                  f"{i['title']} {i['url']}"
                  for n, i in enumerate(items[:15], 1)]
        text = "\n".join(lines)
    stats["tool_result_chars"] = len(text)
    stats["top_titles"] = [i["title"] for i in items[:5]]
    return text, stats


# ------------------------------------------------------------------ model
def ollama_chat(messages):
    body = json.dumps({
        "model": MODEL, "stream": False, "messages": messages,
        "tools": TOOLS,
        "options": {"temperature": 0.2, "num_predict": 320},
    }).encode()
    req = urllib.request.Request(
        OLLAMA + "/api/chat", data=body,
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(r.read())


def msg_parts(messages, cap=4000):
    """Sentry {role, parts} message format; cap long contents so a
    100k-char tool result doesn't blow up the span attribute. The
    exact size is recorded separately in app.* attributes."""
    out = []
    for m in messages:
        content = m.get("content") or ""
        if len(content) > cap:
            content = content[:cap] + f"…[truncated, {len(content)} chars total]"
        parts = [{"type": "text", "content": content}] if content else []
        for tc in m.get("tool_calls") or []:
            parts.append({"type": "tool_call",
                          "id": tc.get("id", ""),
                          "name": tc["function"]["name"],
                          "arguments": tc["function"].get("arguments", {})})
        out.append({"role": m["role"], "parts": parts})
    return json.dumps(out)


# ------------------------------------------------------------------ agent
def run(mode, question):
    dsn = os.environ.get("SENTRY_DSN")
    sentry_sdk.init(
        dsn=dsn,  # None = local mirror only, nothing sent
        traces_sample_rate=1.0,
        release=f"bountyscout@{mode}",
        environment=mode,
        data_collection={"gen_ai": {"inputs": True, "outputs": True}},
        shutdown_timeout=30,
    )
    conversation_id = f"bountyscout-{mode}-{int(time.time())}"
    sentry_ai.set_conversation_id(conversation_id)

    mirror = []
    totals = {"chat_calls": 0, "tool_calls": 0, "tool_errors": 0,
              "input_tokens": 0, "output_tokens": 0}
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": question}]
    final_answer = ""
    started = time.time()

    with sentry_sdk.start_span(
        name=f"invoke_agent {AGENT_NAME}",
        attributes={
            "sentry.op": "gen_ai.invoke_agent",
            "gen_ai.operation.name": "invoke_agent",
            "gen_ai.agent.name": AGENT_NAME,
            "gen_ai.provider.name": "ollama",
            "gen_ai.request.model": MODEL,
            "gen_ai.system_instructions": SYSTEM,
            "gen_ai.tool.definitions": json.dumps(TOOLS),
            "gen_ai.input.messages": msg_parts(messages[1:]),
            "app.mode": mode,
        },
    ) as agent_span:
        trace_id = agent_span.trace_id
        for step in range(6):  # hard cap: a 3B model can loop forever
            with sentry_sdk.start_span(
                name=f"chat {MODEL}",
                attributes={
                    "sentry.op": "gen_ai.chat",
                    "gen_ai.operation.name": "chat",
                    "gen_ai.provider.name": "ollama",
                    "gen_ai.request.model": MODEL,
                    "gen_ai.agent.name": AGENT_NAME,
                    "gen_ai.input.messages": msg_parts(messages),
                },
            ) as chat_span:
                t0 = time.time()
                resp = ollama_chat(messages)
                latency = time.time() - t0
                in_tok = resp.get("prompt_eval_count") or 0
                out_tok = resp.get("eval_count") or 0
                reply = resp["message"]
                finish = "tool_calls" if reply.get("tool_calls") else "stop"
                chat_span.set_attributes({
                    "gen_ai.response.model": resp.get("model", MODEL),
                    "gen_ai.usage.input_tokens": in_tok,
                    "gen_ai.usage.output_tokens": out_tok,
                    "gen_ai.usage.total_tokens": in_tok + out_tok,
                    "gen_ai.response.finish_reasons": json.dumps([finish]),
                    "gen_ai.output.messages": msg_parts([reply]),
                    "app.latency_s": round(latency, 2),
                })
            totals["chat_calls"] += 1
            totals["input_tokens"] += in_tok
            totals["output_tokens"] += out_tok
            mirror.append({"span": f"chat {MODEL}", "op": "gen_ai.chat",
                           "latency_s": round(latency, 2),
                           "input_tokens": in_tok, "output_tokens": out_tok,
                           "finish": finish})
            print(f"[chat] step={step} in={in_tok} out={out_tok} "
                  f"latency={latency:.1f}s finish={finish}", flush=True)
            messages.append(reply)

            tool_calls = reply.get("tool_calls") or []
            if not tool_calls:
                final_answer = reply.get("content", "")
                break
            for tc in tool_calls:
                fname = tc["function"]["name"]
                args = tc["function"].get("arguments") or {}
                if isinstance(args, str):
                    args = json.loads(args or "{}")
                with sentry_sdk.start_span(
                    name=f"execute_tool {fname}",
                    attributes={
                        "sentry.op": "gen_ai.execute_tool",
                        "gen_ai.operation.name": "execute_tool",
                        "gen_ai.tool.name": fname,
                        "gen_ai.tool.call.arguments": json.dumps(args),
                        "gen_ai.agent.name": AGENT_NAME,
                    },
                ) as tool_span:
                    t0 = time.time()
                    try:
                        if fname != "scan_contests":
                            raise ValueError(f"unknown tool {fname}")
                        text, stats = scan_contests(
                            args.get("source", "all"), mode)
                        if stats["errors"]:
                            raise RuntimeError("; ".join(stats["errors"]))
                    except Exception as e:
                        totals["tool_errors"] += 1
                        tool_span.set_attribute("error.type",
                                                type(e).__name__)
                        tool_span.set_attribute("sentry.status.message",
                                                str(e))
                        text = f"ERROR: {e}"
                        stats = {"listings_scanned": 0,
                                 "tool_result_chars": len(text)}
                    tool_latency = time.time() - t0
                    tool_span.set_attributes({
                        "gen_ai.tool.call.result": text[:4000] + (
                            f"…[truncated, {len(text)} chars total]"
                            if len(text) > 4000 else ""),
                        "app.listings_scanned": stats["listings_scanned"],
                        "app.tool_result_chars": stats["tool_result_chars"],
                        "app.latency_s": round(tool_latency, 2),
                    })
                totals["tool_calls"] += 1
                mirror.append({"span": f"execute_tool {fname}",
                               "op": "gen_ai.execute_tool",
                               "latency_s": round(tool_latency, 2),
                               **stats})
                print(f"[tool] {fname}({args}) scanned="
                      f"{stats['listings_scanned']} "
                      f"result_chars={stats['tool_result_chars']} "
                      f"latency={tool_latency:.1f}s", flush=True)
                messages.append({"role": "tool", "content": text,
                                 "tool_name": fname})
        else:
            final_answer = "(stopped: step cap reached)"

        wall = time.time() - started
        agent_span.set_attributes({
            "gen_ai.output.messages": msg_parts(
                [{"role": "assistant", "content": final_answer}]),
            "app.mode": mode,
            "app.chat_calls": totals["chat_calls"],
            "app.tool_calls": totals["tool_calls"],
            "app.tool_errors": totals["tool_errors"],
            "app.input_tokens": totals["input_tokens"],
            "app.output_tokens": totals["output_tokens"],
            "app.total_tokens": totals["input_tokens"]
            + totals["output_tokens"],
            "app.wall_s": round(wall, 2),
            "app.cost_usd": 0.0,  # local model: tokens cost time, not $
        })

    sentry_sdk.flush(timeout=30)
    summary = {"mode": mode, "conversation_id": conversation_id,
               "trace_id": trace_id, "wall_s": round(wall, 2),
               **totals, "answer": final_answer, "spans": mirror}
    out = ROOT / "outputs"
    out.mkdir(exist_ok=True)
    (out / f"run-{mode}.json").write_text(
        json.dumps(summary, indent=1, ensure_ascii=False))
    print(json.dumps({k: summary[k] for k in
                      ("mode", "conversation_id", "trace_id", "wall_s",
                       "chat_calls", "tool_calls", "tool_errors",
                       "input_tokens", "output_tokens")}, indent=1))
    print("\n--- final answer ---\n" + final_answer)
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["naive", "fixed"], required=True)
    ap.add_argument("--question",
                    default="Scan for free game contests worth entering "
                            "and give me the top 5.")
    a = ap.parse_args()
    run(a.mode, a.question)
