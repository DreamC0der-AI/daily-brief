#!/usr/bin/env python3
"""Free machine translation English -> Simplified Chinese for the auto pages (no LLM, no API key).

Engines, tried in order:
  1. Google Translate's free web endpoint (translate.googleapis.com, client=gtx). Best quality, no key,
     but unofficial and rate limited, so requests are spaced out and capped per run.
  2. MyMemory (api.mymemory.translated.net). Free, about 5,000 characters a day without a key;
     set MYMEMORY_EMAIL to raise that to 50,000.
If both fail, the text stays English and is retried on the next build.

Results are cached in data/translations/zh.json (keyed by a hash of the English text), which the
GitHub Action commits, so each string is translated once. Set TRANSLATE=0 to skip all network calls.
"""
import hashlib, json, os, sys, time
from pathlib import Path
import requests

CACHE = Path(__file__).parent / "data" / "translations" / "zh.json"
MAX_REQUESTS = int(os.environ.get("TRANSLATE_MAX", "240"))  # per run, across engines; ~40 strings per day
DELAY = 0.4  # seconds between requests
UA = {"User-Agent": "Mozilla/5.0 (daily-brief translator)"}


def key(text):
    return hashlib.sha1(text.encode()).hexdigest()[:16]


def _google(text):
    r = requests.get("https://translate.googleapis.com/translate_a/single",
                     params={"client": "gtx", "sl": "en", "tl": "zh-CN", "dt": "t", "q": text}, headers=UA, timeout=15)
    r.raise_for_status()
    out = "".join(seg[0] for seg in r.json()[0] if seg and seg[0])
    if not out.strip():
        raise ValueError("empty")
    return out


def _mymemory(text):
    params = {"q": text[:500], "langpair": "en|zh-CN"}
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
    def __init__(self, enabled=None):
        self.enabled = os.environ.get("TRANSLATE", "1") != "0" if enabled is None else enabled
        try:
            self.cache = json.loads(CACHE.read_text())
        except (FileNotFoundError, ValueError):
            self.cache = {}
        self.engines = [("google", _google), ("mymemory", _mymemory)]
        self.strikes = {name: 0 for name, _ in self.engines}
        self.requests = 0
        self.new = 0
        self.failed = 0

    def zh(self, text):
        """Chinese for `text`, or "" if it is not available (the caller then falls back to English)."""
        text = (text or "").strip()
        if not text:
            return ""
        hit = self.cache.get(key(text))
        if hit:
            return hit
        if not self.enabled:
            return ""
        for name, fn in self.engines:
            for attempt in range(2):  # one retry: Google's free endpoint returns the odd transient 500
                if self.requests >= MAX_REQUESTS or self.strikes[name] >= 3:
                    break
                if self.requests:
                    time.sleep(DELAY * (8 if attempt else 1))
                self.requests += 1
                try:
                    out = fn(text).strip()
                except Exception as e:  # rate limit, captcha page, network
                    self.strikes[name] += 1
                    print(f"translate: {name} failed ({type(e).__name__}: {str(e)[:100]})", file=sys.stderr)
                    continue
                self.strikes[name] = 0  # only consecutive failures switch an engine off for the run
                self.cache[key(text)] = out
                self.new += 1
                return out
        self.failed += 1
        return ""

    def save(self):
        if self.new:
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            CACHE.write_text(json.dumps(self.cache, ensure_ascii=False, indent=0, sort_keys=True) + "\n")
        if self.new or self.failed:
            print(f"translate: {self.new} new, {self.failed} left in English, {len(self.cache)} cached")


if __name__ == "__main__":  # quick manual check: python translate.py "some English text"
    t = Translator()
    for s in sys.argv[1:]:
        print(t.zh(s) or "(no translation)")
    t.save()
