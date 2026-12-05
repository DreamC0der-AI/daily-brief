#!/usr/bin/env python3
"""Free machine translation between English and Simplified Chinese (no LLM, no API key).

Engines, tried in order:
  1. Google Translate's free web endpoint (translate.googleapis.com, client=gtx). Best quality, no key,
     but unofficial and rate limited, so requests are spaced out and capped per run.
  2. MyMemory (api.mymemory.translated.net). Free, about 5,000 characters a day without a key;
     set MYMEMORY_EMAIL to raise that to 50,000.
If both fail, the text stays English and is retried on the next build.

Headlines and summaries are cached in data/translations/zh.json (keyed by a hash of the source text;
Chinese -> English entries carry an "en:" prefix), which the GitHub Action commits, so each string is
translated once. Article bodies go through `many()` with a memory-only Translator; articles.py stores
the result in data/articles/DATE.json instead. Set TRANSLATE=0 to skip all network calls.
"""
import hashlib, json, os, sys, time
from pathlib import Path
import requests

CACHE = Path(__file__).parent / "data" / "translations" / "zh.json"
MAX_REQUESTS = int(os.environ.get("TRANSLATE_MAX", "240"))  # per Translator per run, across engines
CHUNK = 1800  # characters per request when translating article bodies
DELAY = 0.4  # seconds between requests
UA = {"User-Agent": "Mozilla/5.0 (daily-brief translator)"}


def key(text):
    return hashlib.sha1(text.encode()).hexdigest()[:16]


LANG = {"en": "en", "zh": "zh-CN"}


def _google(text, sl, tl):
    r = requests.get("https://translate.googleapis.com/translate_a/single",
                     params={"client": "gtx", "sl": LANG[sl], "tl": LANG[tl], "dt": "t", "q": text}, headers=UA, timeout=20)
    r.raise_for_status()
    out = "".join(seg[0] for seg in r.json()[0] if seg and seg[0])
    if not out.strip():
        raise ValueError("empty")
    return out


def _mymemory(text, sl, tl):
    params = {"q": text[:500], "langpair": f"{LANG[sl]}|{LANG[tl]}"}
    if os.environ.get("MYMEMORY_EMAIL"):
        params["de"] = os.environ["MYMEMORY_EMAIL"]
    r = requests.get("https://api.mymemory.translated.net/get", params=params, headers=UA, timeout=15)
    r.raise_for_status()
    j = r.json()
    out = (j.get("responseData") or {}).get("translatedText") or ""
    if str(j.get("responseStatus")) != "200" or not out.strip() or "MYMEMORY WARNING" in out:
        raise ValueError(f"mymemory: {j.get('responseStatus')} {out[:80]}")
    return out


class Translator:
    def __init__(self, enabled=None, cache=CACHE, max_requests=MAX_REQUESTS):
        self.enabled = os.environ.get("TRANSLATE", "1") != "0" if enabled is None else enabled
        self.path = cache  # None: memory only
        self.max_requests = max_requests
        try:
            self.cache = json.loads(cache.read_text()) if cache else {}
        except (FileNotFoundError, ValueError):
            self.cache = {}
        self.engines = [("google", _google), ("mymemory", _mymemory)]
        self.strikes = {name: 0 for name, _ in self.engines}
        self.requests = 0
        self.new = 0
        self.failed = 0

    def zh(self, text):
        """Chinese for English `text`, or "" if it is not available (the caller then falls back to English)."""
        return self.translate(text, "en", "zh")

    def en(self, text):
        """English for Chinese `text`, or "" if it is not available."""
        return self.translate(text, "zh", "en")

    def translate(self, text, sl, tl):
        text = (text or "").strip()
        if not text:
            return ""
        k = key(text) if tl == "zh" else f"{tl}:{key(text)}"
        hit = self.cache.get(k)
        if hit:
            return hit
        if not self.enabled:
            return ""
        for name, fn in self.engines:
            for attempt in range(2):  # one retry: Google's free endpoint returns the odd transient 500
                if self.requests >= self.max_requests or self.strikes[name] >= 3:
                    break
                if self.requests:
                    time.sleep(DELAY * (8 if attempt else 1))
                self.requests += 1
                try:
                    out = fn(text, sl, tl).strip()
                except Exception as e:  # rate limit, captcha page, network
                    self.strikes[name] += 1
                    print(f"translate: {name} failed ({type(e).__name__}: {str(e)[:100]})", file=sys.stderr)
                    continue
                self.strikes[name] = 0  # only consecutive failures switch an engine off for the run
                self.cache[k] = out
                self.new += 1
                return out
        self.failed += 1
        return ""

    def many(self, paras, sl, tl):
        """Translate a list of paragraphs, several per request. Returns a list of the same length;
        a paragraph that could not be translated comes back as ""."""
        out = [""] * len(paras)
        todo = []
        for i, p in enumerate(paras):
            hit = self.cache.get(key(p) if tl == "zh" else f"{tl}:{key(p)}")
            if hit:
                out[i] = hit
            elif p.strip():
                todo.append(i)
        batch, size = [], 0
        for i in todo + [None]:
            if i is not None and size + len(paras[i]) < CHUNK:
                batch.append(i)
                size += len(paras[i]) + 1
                continue
            if batch:
                joined = self.translate("\n".join(paras[j] for j in batch), sl, tl) if len(batch) > 1 else ""
                parts = [x.strip() for x in joined.split("\n")] if joined else []
                if len(parts) == len(batch) and all(parts):
                    for j, t in zip(batch, parts):
                        out[j] = t
                else:  # the engine merged or split lines: go one paragraph at a time
                    for j in batch:
                        out[j] = self.translate(paras[j], sl, tl)
            batch, size = ([i], len(paras[i]) + 1) if i is not None else ([], 0)
        return out

    def save(self):
        if self.new and self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.cache, ensure_ascii=False, indent=0, sort_keys=True) + "\n")
        if self.new or self.failed:
            print(f"translate: {self.new} new, {self.failed} left in English, {len(self.cache)} cached")


if __name__ == "__main__":  # quick manual check: python translate.py "some English text"
    t = Translator()
    for s in sys.argv[1:]:
        print(t.zh(s) or "(no translation)")
    t.save()
