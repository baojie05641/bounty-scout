#!/usr/bin/env python3
"""BountyScout scanner: fetch free game bounties/jams from make.fun + itch.io.

Read-only. No login, no entry, no payment. Writes JSON + Markdown report and
keeps a seen-state file so repeat runs only flag new opportunities.
"""
import json, re, sys, urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UA = {"User-Agent": "Mozilla/5.0 (BountyScout/1.0; read-only scanner)"}
KEYWORDS = ("game", "jam", "ai", "browser", "open world", "kart", "racer")
EXCLUDE = ("hentai", "adult", "nsfw", "erotic", "18+")

def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "replace")

def clean(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s)).strip()

def scan_makefun(html):
    out = []
    for slug in sorted(set(re.findall(r"/bounty/([a-z0-9][a-z0-9-]+)", html))):
        title = slug.rsplit("-", 2)[0].replace("-", " ").title() if slug[-1].isdigit() else slug.replace("-", " ").title()
        out.append({"source": "make.fun", "title": title,
                    "url": f"https://make.fun/bounty/{slug}"})
    return out

def scan_itch(html):
    out, seen = [], set()
    for slug, label in re.findall(r'href="/jam/([^"]+)"[^>]*>(.*?)</a>', html, re.S):
        title = clean(label)
        if slug in seen or not title or len(title) < 3:
            continue
        seen.add(slug)
        out.append({"source": "itch.io", "title": title,
                    "url": f"https://itch.io/jam/{slug}"})
    return out

def score(item):
    t = (item["title"] + " " + item["url"]).lower()
    return sum(1 for k in KEYWORDS if k in t)

def main():
    now = datetime.now(timezone.utc)
    items, errors = [], []
    for name, url, fn in [("make.fun", "https://make.fun/", scan_makefun),
                          ("itch.io", "https://itch.io/jams", scan_itch)]:
        try:
            got = fn(fetch(url))
            print(f"[scan] {name}: {len(got)} listings")
            items += got
        except Exception as e:
            errors.append(f"{name}: {e}")
            print(f"[scan] {name} FAILED: {e}", file=sys.stderr)
    items = [i for i in items
             if not any(x in (i["title"] + i["url"]).lower() for x in EXCLUDE)]
    for it in items:
        it["score"] = score(it)
    items.sort(key=lambda x: -x["score"])

    state_path = ROOT / "state" / "seen.json"
    seen = set(json.loads(state_path.read_text())) if state_path.exists() else set()
    new = [i for i in items if i["url"] not in seen]
    state_path.parent.mkdir(exist_ok=True)
    state_path.write_text(json.dumps(sorted(seen | {i["url"] for i in items}), indent=1))
    (ROOT / "reports").mkdir(exist_ok=True)
    stamp = now.strftime("%Y-%m-%d-%H%M")
    report = {"generated_utc": now.isoformat(), "total": len(items),
              "new": len(new), "errors": errors, "items": items, "new_items": new}
    (ROOT / "reports" / f"scan-{stamp}.json").write_text(json.dumps(report, indent=1))
    lines = [f"# BountyScout report {stamp} UTC", "",
             f"Scanned {len(items)} listings, {len(new)} new since last run.", "",
             "## Top matches (game/AI keywords)"]
    lines += [f"- [{i['source']}] [{i['title']}]({i['url']}) (score {i['score']})"
              for i in items[:15]]
    lines += ["", "## New since last run"]
    lines += [f"- [{i['source']}] [{i['title']}]({i['url']})" for i in new[:15]] or ["- none"]
    md = ROOT / "reports" / f"scan-{stamp}.md"
    md.write_text("\n".join(lines) + "\n")
    print(f"[scan] wrote {md} total={len(items)} new={len(new)}")
    print("\n".join(lines[:20]))

if __name__ == "__main__":
    main()
