#!/usr/bin/env python3
"""Render each day's edition into site/.

Sources, in order: data/articles/DATE.json (full stories fetched and translated by articles.py, the normal
case), digests/DATE.json (hand-written digests from before December 2026), and data/candidates/DATE.json
(fallback: headlines and feed excerpts only, for days whose articles have not been fetched).

Each day produces two pages: YYYY-MM-DD.html (English) and YYYY-MM-DD.zh.html (Chinese),
each with its own Open Graph tags and preview card so shared links show the right language.
"""
import datetime as dt, html, json, re, shutil
from pathlib import Path
import og
from articles import clean_excerpt as _clean, pick_items
from translate import Translator

ROOT = Path(__file__).parent
SITE = ROOT / "site"
BASE_URL = "https://dreamc0der-ai.github.io/daily-brief/"
TOPICS = {"ai": ("AI", "人工智能"), "tech": ("Tech", "科技"), "crypto": ("Crypto", "加密货币"), "bio": ("Bio", "生物医药")}
TEMPLATE = (ROOT / "templates" / "page.html").read_text()
T = {  # UI strings
    "en": dict(archive="Archive", share="Share", indepth="In depth", briefs="Briefs", items="items",
               readat="Original at {src}", readat_tr="Original at {src}, translated from Chinese", more_paras="Continue reading", fold="Show less", share_page="Share today's brief", share_item="Share this story", wechat="WeChat", wechat_hint="Scan in WeChat, or copy the link and paste it into a chat",
               copy="Copy link", copied="Copied", copytext="Copy text", native="More…", other_lang="中文",
               site_title="Daily Brief", desc_suffix="", wx_guide_title="Share from WeChat's own menu", wx_guide_text="Tap the ··· button in the top-right corner and choose Send to Chat. WeChat builds the card from this page.", wx_guide_tap="Tap anywhere to close", moments="Moments", moments_title="Share to Moments", moments_text="Tap the ··· button in the top-right corner and choose Share to Moments. WeChat builds the card from this page; tapping the card opens it.", moments_qr="Scan with WeChat to open this page there, then tap ··· in the top-right and choose Share to Moments. The link is also copied."),
    "zh": dict(archive="往期", share="分享", indepth="深度", briefs="简讯", items="条",
               readat="原文：{src}", readat_tr="原文：{src}（英文，机器翻译）", more_paras="继续阅读", fold="收起", share_page="分享今日简报", share_item="分享这条新闻", wechat="微信", wechat_hint="用微信扫一扫，或复制链接后粘贴到聊天中",
               copy="复制链接", copied="已复制", copytext="复制文字", native="更多…", other_lang="EN",
               site_title="Daily Brief 每日简报", desc_suffix="", wx_guide_title="请用微信右上角菜单分享", wx_guide_text="点击右上角的 ··· 按钮，选择“发送给朋友”，微信会自动生成本页的卡片。", wx_guide_tap="点击任意位置关闭", moments="朋友圈", moments_title="分享到朋友圈", moments_text="点击右上角的 ··· 按钮，选择“分享到朋友圈”。微信会自动生成本页卡片，点击卡片即可打开。", moments_qr="用微信扫码打开本页，再点右上角 ··· 选择“分享到朋友圈”。链接也已复制。"),
}


def esc(s):
    return html.escape(s or "", quote=True)


def load_json(p):
    return json.loads(p.read_text())


def pick(it, key, lang):
    v = it.get(f"{key}_{lang}")
    if isinstance(v, list):  # article paragraphs: untranslated ones fall back to the original language
        alt = it.get(f"{key}_{'en' if lang == 'zh' else 'zh'}") or []
        return [a or b for a, b in zip(v, alt)] if len(alt) == len(v) else v
    return v or it.get(f"{key}_{'en' if lang == 'zh' else 'zh'}") or ""


def paras(it, lang):
    v = pick(it, "summary", lang)
    return [p.strip() for p in (v if isinstance(v, list) else v.split("\n\n")) if p and p.strip()]


SUBHEAD = re.compile(r"[.!?:;,。！？：；，…”\"')）]$")


def blocks_for(it, lang):
    """[(kind, value)] in `lang`. Articles files carry structured blocks; older data carries paragraphs, where a
    short line without closing punctuation is taken as a subheading."""
    other = "en" if lang == "zh" else "zh"
    if it.get("blocks"):
        return [(b["k"], b.get(lang) or b.get(other)) for b in it["blocks"]]
    return [("h" if len(p) < 70 and not SUBHEAD.search(p) else "p", p) for p in paras(it, lang)]


def block_html(k, v):
    if k == "h":
        return f'<h4 class="subhead">{esc(v)}</h4>'
    if k == "quote":
        return f"<blockquote><p>{esc(v)}</p></blockquote>"
    if k == "code":
        return f'<pre class="code" translate="no"><code>{esc(v)}</code></pre>'
    if k in ("ul", "ol"):
        return f"<{k}>" + "".join(f"<li>{esc(x)}</li>" for x in v) + f"</{k}>"
    if k == "table":
        rows = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in v)
        return f'<div class="tbl"><table>{rows}</table></div>'
    return f"<p>{esc(v)}</p>"


def body_html(blocks, lang, keep):
    """The first `keep` prose paragraphs open (with anything before them), the rest behind a "continue reading" fold."""
    s = T[lang]
    cut, seen = len(blocks), 0
    for i, (k, _) in enumerate(blocks):
        if k in ("p", "quote"):
            seen += 1
            if seen == keep:
                cut = i + 1
                break
    head = "".join(block_html(k, v) for k, v in blocks[:cut])
    if len(blocks) <= cut:
        return head
    rest = "".join(block_html(k, v) for k, v in blocks[cut:])
    return (head + f'<details class="rest"><summary><span class="open">{s["more_paras"]}</span><span class="shut">{s["fold"]}</span>'
            f'<small>+{len(blocks) - cut}</small></summary>{rest}</details>')


def source_link(it, lang):
    s = T[lang]
    translated = (it.get("blocks") or it.get("paras_en")) and it.get("lang") != lang  # articles file: the text was machine-translated
    label = (s["readat_tr"] if translated else s["readat"]).format(src=it["source"])
    return f'<p class="more"><a href="{esc(it["url"])}" target="_blank" rel="noopener">{esc(label)} ↗</a></p>'


def clean_excerpt(text, limit):
    """Feed excerpt without Hacker News boilerplate or bare URLs, cut at a word boundary."""
    text = _clean(text)
    if len(text) > limit:
        cut = text[:limit]
        text = (cut[:cut.rfind(" ")] if " " in cut[limit // 2:] else cut).rstrip(" ,;:") + "…"
    return text


def articles_digest(art):
    """data/articles/DATE.json -> the digest shape the renderer takes; paragraphs stay as lists."""
    return {"date": art["date"], "intro_en": "", "intro_zh": "", "items": [
        {**it, "summary_en": it.get("paras_en", ""), "summary_zh": it.get("paras_zh", "")} for it in art["items"]]}


def auto_digest(cand, tr):
    """Fallback for a day without an articles file: headlines and feed excerpts only."""
    items = []
    for it in pick_items(cand):
        en = it["lang"] == "en"
        summary = clean_excerpt(it["excerpt"], 280 if en else 160)
        items.append({"id": it["id"], "kind": "short", "topic": it["topic"], "url": it["url"], "source": it["source"], "image": it["image"],
                      "title_en": it["title"] if en else "", "summary_en": summary if en else "",
                      # Chinese page: machine translation of English items (cached); empty falls back to English
                      "title_zh": tr.zh(it["title"]) if en else it["title"], "summary_zh": tr.zh(summary) if en else summary})
    return {"date": cand["date"], "items": items, "intro_en": "", "intro_zh": ""}


def page_name(date, lang):
    return f"{date}.html" if lang == "en" else f"{date}.zh.html"


def date_label(day, lang):
    if lang == "en":
        return day.strftime("%A, %B %-d, %Y")
    return f"{day.year}年{day.month}月{day.day}日 " + "周一周二周三周四周五周六周日"[day.weekday()*2:day.weekday()*2+2]


def share_attrs(title, url):
    return f'data-share-title="{esc(title)}" data-share-url="{esc(url)}"'


def render_long(it, i, lang, page_url):
    s = T[lang]
    tag = TOPICS.get(it["topic"], (it["topic"], it["topic"]))[0 if lang == "en" else 1]
    title = pick(it, "title", lang)
    item_url = f"{page_url}#{it['id']}"
    img = f'<figure class="hero"><img src="{esc(it["image"])}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.parentNode.remove()"></figure>' if it.get("image") else ""
    body = body_html(blocks_for(it, lang), lang, keep=3 if i == 1 else 2)
    why = f'<p class="why">{esc(pick(it, "why", lang))}</p>' if it.get("why_en") or it.get("why_zh") else ""
    return f'''<article class="long t-{esc(it["topic"])}" id="{esc(it["id"])}">
  <h2><a href="#{esc(it["id"])}">{esc(title)}</a></h2>
  <div class="meta"><span class="num">{i:02d}</span><span class="tag {esc(it["topic"])}">{tag}</span><span class="src">{esc(it["source"])}</span>
    <button class="share-btn small" {share_attrs(title, item_url)} data-share-qr="{esc(it['id'])}" aria-label="{s['share_item']}">{ICON_SHARE}</button></div>
  {img}
  <div class="body">{body}</div>
  {why}
  {source_link(it, lang)}
  <template id="qr-{esc(it['id'])}">{og.qr_svg(item_url)}</template>
</article>'''


def render_short(it, lang):
    tag = TOPICS.get(it["topic"], (it["topic"], it["topic"]))[0 if lang == "en" else 1]
    img = f'<figure class="thumb"><img src="{esc(it["image"])}" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.parentNode.remove()"></figure>' if it.get("image") else ""
    return f'''<article class="short t-{esc(it["topic"])}" id="{esc(it["id"])}">
  {img}
  <div class="sbody">
    <h3><a href="#{esc(it["id"])}">{esc(pick(it, "title", lang))}</a></h3>
    <div class="meta"><span class="tag {esc(it["topic"])}">{tag}</span><span class="src">{esc(it["source"])}</span></div>
    <div class="sum">{body_html(blocks_for(it, lang), lang, keep=1)}</div>
    {source_link(it, lang)}
  </div>
</article>'''


ICON_SHARE = '<svg aria-hidden="true" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 12v7a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-7"/><path d="M16 6l-4-4-4 4"/><path d="M12 2v13"/></svg>'


def render_page(d, dates, lang):
    s = T[lang]
    date = d["date"]
    page_url = BASE_URL + page_name(date, lang)
    items = d["items"]
    longs = [it for it in items if it.get("kind") == "long"]
    shorts = [it for it in items if it.get("kind") != "long"]
    panels = []  # In depth and Briefs as two tabs; each opens with a full-width numbered contents list
    if longs:
        panels.append(("depth", s["indepth"], longs, "".join(render_long(it, i, lang, page_url) for i, it in enumerate(longs, 1))))
    if shorts:
        panels.append(("briefs", s["briefs"], shorts, '<div class="shorts">' + "".join(render_short(it, lang) for it in shorts) + "</div>"))
    sections = []
    if panels:
        tabs = "".join(f'<button type="button" role="tab" id="tab-{k}" aria-controls="{k}" aria-selected="{"true" if n == 0 else "false"}" '
                       f'data-tab="{k}">{label}<small>{len(its)}</small></button>' for n, (k, label, its, _) in enumerate(panels))
        sections.append(f'<div class="tabs" role="tablist">{tabs}</div>')
        for k, label, its, body in panels:
            toc = '<ol class="toc">' + "".join(f'<li><a href="#{esc(it["id"])}"><b>{n:02d}</b><span>{esc(pick(it, "title", lang))}</span></a></li>'
                                               for n, it in enumerate(its, 1)) + "</ol>"
            sections.append(f'<section id="{k}" class="panel" role="tabpanel" aria-labelledby="tab-{k}">{toc}{body}</section>')
    idx = dates.index(date)
    earlier, later = ("Earlier", "Later") if lang == "en" else ("前一天", "后一天")
    prev = f'<a rel="prev" href="{page_name(dates[idx+1], lang)}"><small>{earlier}</small>{dates[idx+1]}</a>' if idx + 1 < len(dates) else "<span></span>"
    nxt = f'<a rel="next" href="{page_name(dates[idx-1], lang)}"><small>{later}</small>{dates[idx-1]}</a>' if idx > 0 else "<span></span>"
    day = dt.date.fromisoformat(date)
    label = date_label(day, lang)
    intro = pick(d, "intro", lang)
    headlines = [pick(it, "title", lang) for it in (longs or shorts)[:3]]
    share_title = f"{s['site_title']} · {label}"
    share_text = share_title + "\n\n" + "\n".join(f"{i}. {h}" for i, h in enumerate(headlines, 1))
    ext = "jpg" if d.get("_photo") else "png"
    og_img = f"og/{date}.{lang}.{ext}"
    sq_img = f"og/{date}.{lang}.sq.{ext}"
    desc = intro or " · ".join(headlines)
    desc = desc if len(desc) < 200 else desc[:197] + "…"
    other = page_name(date, "zh" if lang == "en" else "en")
    repl = {
        "{{LANG}}": "zh-CN" if lang == "zh" else "en", "{{LANGCODE}}": lang, "{{TITLE}}": esc(share_title),
        "{{DESC}}": esc(desc), "{{URL}}": esc(page_url), "{{OG_IMAGE}}": esc(BASE_URL + og_img), "{{OTHER_URL}}": esc(other),
        "{{OTHER_LANG}}": s["other_lang"], "{{ARCHIVE}}": s["archive"], "{{SHARE}}": s["share"], "{{DATE}}": date,
        "{{DATE_LONG}}": esc(label), "{{COUNT}}": str(len(items)), "{{ITEMS_WORD}}": s["items"],
        "{{INTRO}}": esc(intro), "{{INDEPTH}}": s["indepth"], "{{BRIEFS}}": s["briefs"], "{{SECTIONS}}": "\n".join(sections),
        "{{PREV}}": prev, "{{NEXT}}": nxt, "{{SHARE_TITLE}}": esc(share_title), "{{SHARE_TEXT}}": esc(share_text),
        "{{SHARE_PAGE}}": s["share_page"], "{{SHARE_ITEM}}": s["share_item"], "{{WECHAT}}": s["wechat"], "{{WECHAT_HINT}}": s["wechat_hint"],
        "{{COPY}}": s["copy"], "{{COPIED}}": s["copied"], "{{COPYTEXT}}": s["copytext"], "{{NATIVE}}": s["native"],
        "{{PAGE_QR}}": og.qr_svg(page_url), "{{SQ_IMAGE}}": sq_img, "{{WX_GUIDE_TITLE}}": s["wx_guide_title"], "{{WX_GUIDE_TEXT}}": s["wx_guide_text"], "{{WX_GUIDE_TAP}}": s["wx_guide_tap"], "{{MOMENTS}}": s["moments"], "{{MOMENTS_TITLE}}": s["moments_title"], "{{MOMENTS_TEXT}}": s["moments_text"], "{{MOMENTS_QR}}": s["moments_qr"], "{{ICON}}": ICON_SHARE, "{{INDEX_HREF}}": "index.html" if lang == "en" else "index.zh.html",
    }
    out = TEMPLATE
    for k, v in repl.items():
        out = out.replace(k, v)
    return out, (label, headlines, og_img, sq_img)


def render_archive(dates):
    rows = "".join(f'<li><span class="d">{d}</span> <a href="{page_name(d, "en")}">English</a> <a href="{page_name(d, "zh")}" lang="zh">中文</a></li>' for d in dates)
    out, _ = render_page({"date": dates[0], "items": [], "intro_en": "", "intro_zh": ""}, dates, "en")
    # crude but effective: swap the body of the latest page for the archive list
    out = out.replace('<section id="depth">', "").replace("</section>", "")
    start, end = out.index('<h1 class="date">'), out.index('<div class="pager">')
    return out[:start] + f'<h1 class="date">Archive <span lang="zh">往期</span></h1><ul class="archive">{rows}</ul>' + out[end:]


def main():
    if SITE.exists():
        shutil.rmtree(SITE)
    (SITE / "og").mkdir(parents=True)
    arts = {p.stem: p for p in (ROOT / "data" / "articles").glob("*.json")}
    digests = {p.stem: p for p in (ROOT / "digests").glob("*.json")}
    cands = {p.stem: p for p in (ROOT / "data" / "candidates").glob("*.json")}
    dates = sorted(set(arts) | set(digests) | set(cands), reverse=True)
    if not dates:
        raise SystemExit("nothing to build")
    tr = Translator()
    for date in dates:
        if date in arts:
            d = articles_digest(load_json(arts[date]))
        elif date in digests:
            d = load_json(digests[date])
        else:
            d = auto_digest(load_json(cands[date]), tr)
        lead = next((it for it in d["items"] if it.get("kind") == "long" and it.get("image")), None) or \
               next((it for it in d["items"] if it.get("image")), None)
        d["_photo"] = og.fetch_photo(lead["image"]) if lead else None
        for lang in ("en", "zh"):
            page, (label, headlines, og_img, sq_img) = render_page(d, dates, lang)
            (SITE / page_name(date, lang)).write_text(page)
            if d["_photo"]:
                og.photo_cards(d["_photo"], SITE / og_img, SITE / sq_img)
            else:
                og.card(label, headlines, lang, SITE / og_img)
                og.square(date if lang == "en" else label, headlines[0] if headlines else "", lang, SITE / sq_img)
            if date == dates[0]:
                # index pages: same content, plus a one-time language redirect on the English landing page
                idx = page
                if lang == "en":
                    idx = idx.replace("<!--INDEX_REDIRECT-->", '<script>try{var l=localStorage.getItem("dailybrief-lang")||((navigator.language||"").startsWith("zh")?"zh":"en");if(l==="zh"&&!location.hash)location.replace("index.zh.html")}catch(e){}</script>')
                (SITE / ("index.html" if lang == "en" else "index.zh.html")).write_text(idx)
    tr.save()
    (SITE / "archive.html").write_text(render_archive(dates))
    (SITE / ".nojekyll").write_text("")
    for f in (ROOT / "static").glob("*"):
        shutil.copy(f, SITE / f.name)
    print(f"built {len(dates)} day(s) x 2 languages -> site/  latest={dates[0]} full_articles={dates[0] in arts}")


if __name__ == "__main__":
    main()
