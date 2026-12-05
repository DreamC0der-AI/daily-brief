#!/usr/bin/env python3
"""Pick each day's stories, fetch their full text from the publishers' pages and translate it.

Writes data/articles/DATE.json, which build.py renders as the day's edition and the GitHub Action
commits, so each day is fetched and translated once:

  {"date": ..., "generated_at": ..., "items": [
     {"id", "kind": "long"|"short", "topic", "url", "source", "image", "lang", "status": "full"|"excerpt",
      "title_en", "title_zh", "paras_en": [...], "paras_zh": [...]}, ...]}

The text is extracted with trafilatura; when a page gives nothing usable (paywall, PDF, video, block)
the feed excerpt is used instead and the story still links to its source. English stories are
translated into Chinese and Chinese stories into English (translate.py, free endpoints, no key).

Usage:
  python articles.py                 # newest candidates day without an articles file
  python articles.py --date 2026-12-04 [--force]
"""
import argparse, concurrent.futures as cf, datetime as dt, json, re, sys
from pathlib import Path

from urllib.parse import urlparse

import requests
import trafilatura

from translate import Translator

ROOT = Path(__file__).parent
CANDS = ROOT / "data" / "candidates"
OUT = ROOT / "data" / "articles"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
      "Accept-Language": "en-US,en;q=0.9,zh-CN;q=0.8"}
QUOTA = {"ai": 6, "tech": 6, "crypto": 4, "bio": 4}  # 20 stories a day
LONG = 10            # the top-scoring stories with full text run as "In depth"; the rest as briefs
MAX_CHARS = 9000     # article text kept per story (about 1,500 English words), cut at a paragraph
MIN_CHARS = 400      # less than this counts as "no article text"
HN_BOILERPLATE = re.compile(r"(Article URL|Comments URL):\s*\S+|Points:\s*\d+|#\s*Comments:\s*\d+")
NOISE = re.compile(r"^(advertisement|subscribe|sign up|related:|read more|share this|image:|photo:|credit:|access options)|newsletter|all rights reserved|cookie"
                   r"|thank you for visiting|browser version with limited support|up to date browser|compatibility mode|without styles and javascript", re.I)
PAYWALL = re.compile(r"access options|subscribe to (this journal|continue|read)|buy this article|this content is for subscribers|"
                     r"already a subscriber|get nature\+|to continue reading", re.I)
TRIES = 5  # per open slot: how many candidates to try before giving up on full text for it


def clean_excerpt(text):
    text = HN_BOILERPLATE.sub(" ", text or "")
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"^.{0,60}Published online:[^;]*;\s*doi:\S+", " ", text)  # Nature feed prefix
    return re.sub(r"\s+", " ", text).strip()


def ranked_by_topic(cand):
    by_topic = {}
    for it in cand["items"]:
        by_topic.setdefault(it["topic"], []).append(it)
    return {t: sorted(by_topic.get(t, []), key=lambda x: -x["score"]) for t in QUOTA}


def pick_items(cand):
    """The day's 20 stories by score and topic quota (headline-only fallback; articles.py prefers stories with text)."""
    return [it for t, q in QUOTA.items() for it in ranked_by_topic(cand)[t][:q]]


def pick_with_text(cand):
    """Like pick_items, but a story whose page gives no text and whose feed has no excerpt is replaced by the
    next-best story of its topic, a few tries per slot. Returns [(item, paragraphs or [])]."""
    ranked = ranked_by_topic(cand)
    chosen = {t: [] for t in QUOTA}
    pos = {t: 0 for t in QUOTA}
    with cf.ThreadPoolExecutor(8) as ex:
        for _ in range(TRIES):
            jobs = []
            for t, q in QUOTA.items():
                good = sum(1 for it, ps in chosen[t] if ps or clean_excerpt(it.get("excerpt")))
                need = q - good
                jobs += ranked[t][pos[t]:pos[t] + need]
                pos[t] += need
            if not jobs:
                break
            for it, ps in zip(jobs, ex.map(lambda it: extract(it["url"]), jobs)):
                chosen[it["topic"]].append((it, ps))
    out = []
    for t, q in QUOTA.items():
        rows = chosen[t]
        ok = [r for r in rows if r[1] or clean_excerpt(r[0].get("excerpt"))]
        out += (ok + [r for r in rows if r not in ok])[:q]  # top up with headline-only stories if nothing better
    return out


def extract(url):
    """Paragraphs of the article at `url`, or [] if nothing usable came back."""
    try:
        r = requests.get(url, headers=UA, timeout=25)
        if r.status_code >= 400 or "html" not in r.headers.get("content-type", "html"):
            return []
        text = trafilatura.extract(r.content, url=url, include_comments=False, include_tables=False,
                                   include_images=False, favor_precision=True, deduplicate=True) or ""
    except Exception as e:
        print(f"  fetch failed {url[:80]}: {type(e).__name__}", file=sys.stderr)
        return []
    if PAYWALL.search(text):  # a teaser behind a paywall notice counts as no text
        return []
    paras, total = [], 0
    for p in (re.sub(r"\s+", " ", x).strip() for x in text.split("\n")):
        if len(p) < 2 or NOISE.search(p[:60]) and len(p) < 200:
            continue
        if total + len(p) > MAX_CHARS and paras:
            break
        paras.append(p)
        total += len(p)
    return paras if total >= MIN_CHARS else []


def build_day(date, force=False):
    out = OUT / f"{date}.json"
    if out.exists() and not force:
        print(f"{out} exists; use --force to redo it")
        return
    cand = json.loads((CANDS / f"{date}.json").read_text())
    rows = pick_with_text(cand)
    titles = Translator()                                   # shared, committed cache
    texts = Translator(cache=None, max_requests=600)        # bodies: stored in the articles file instead
    items = []
    for it, paras in rows:
        status = "full" if paras else "excerpt"
        if not paras:
            ex_ = clean_excerpt(it.get("excerpt"))
            paras = [ex_] if ex_ else []
        en = it["lang"] == "en"
        other = texts.many(paras, "en", "zh") if en else texts.many(paras, "zh", "en")
        other_title = titles.zh(it["title"]) if en else titles.en(it["title"])
        source = it["source"]
        if source.startswith("Hacker News"):  # name the site the story is on, not the aggregator
            source = re.sub(r"^www\.", "", urlparse(it["url"]).netloc) or source
        items.append({"id": it["id"], "topic": it["topic"], "url": it["url"], "source": source, "image": it.get("image"),
                      "lang": it["lang"], "score": it["score"], "status": status,
                      "title_en": it["title"] if en else other_title, "title_zh": other_title if en else it["title"],
                      "paras_en": paras if en else other, "paras_zh": other if en else paras})
        done = sum(1 for x in other if x)
        print(f"{it['id']:11} {it['topic']:6} {status:7} {len(paras):3} paras  translated {done}/{len(paras)}  {it['title'][:60]}")
    # In depth: the best-scored stories that have full text; everything else is a brief.
    ranked = sorted(items, key=lambda x: (x["status"] != "full", -x["score"]))
    for i, x in enumerate(ranked):
        x["kind"] = "long" if i < LONG and x["status"] == "full" else "short"
    items = [x for x in ranked if x["kind"] == "long"] + [x for x in ranked if x["kind"] == "short"]
    OUT.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"date": date, "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                               "items": items}, ensure_ascii=False, indent=1) + "\n")
    titles.save()
    texts.save()
    print(f"wrote {out}: {sum(x['status'] == 'full' for x in items)}/{len(items)} with full text")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", action="append", help="day to build (repeatable); default: newest day without a file")
    ap.add_argument("--force", action="store_true", help="refetch and retranslate even if the file exists")
    a = ap.parse_args()
    dates = a.date or [p.stem for p in sorted(CANDS.glob("*.json"), reverse=True)[:1] if not (OUT / f"{p.stem}.json").exists()]
    for d in dates:
        build_day(d, a.force)


if __name__ == "__main__":
    main()
