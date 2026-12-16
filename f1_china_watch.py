#!/usr/bin/env python3
# Ловит анонсы старта продаж билетов на ГП Китая. Только stdlib.
import os, re, json, html, hashlib, urllib.request, urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

STATE_FILE = os.getenv("STATE_FILE", "state.json")
TG_TOKEN   = os.getenv("TG_TOKEN", "")
TG_CHAT    = os.getenv("TG_CHAT", "")
NTFY_TOPIC = os.getenv("NTFY_TOPIC", "")          # альтернатива телеге, можно пусто
YEAR       = os.getenv("TARGET_YEAR", "2027")
EXTRA_FEEDS = [u.strip() for u in os.getenv("EXTRA_FEEDS", "").split(",") if u.strip()]
WATCH_URLS  = [u.strip() for u in os.getenv("WATCH_URLS", "").split(",") if u.strip()]
MAX_AGE_H   = int(os.getenv("MAX_AGE_H", "96"))

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

def http(url, data=None, headers=None, timeout=25):
    h = {"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    if headers: h.update(headers)
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
        return r.read()

def gnews(q, hl="zh-CN", gl="CN", ceid="CN:zh-Hans"):
    return ("https://news.google.com/rss/search?q=" + urllib.parse.quote(q + " when:14d")
            + f"&hl={hl}&gl={gl}&ceid={ceid}")

FEEDS = [
    gnews("F1中国大奖赛 门票"),
    gnews("F1中国大奖赛 开票 OR 开售"),
    gnews("久事体育 F1 售票"),
    gnews(f"F1 上海站 门票 {YEAR}"),
    gnews("Chinese Grand Prix tickets on sale", "en-US", "US", "US:en"),
    gnews(f"Shanghai F1 {YEAR} tickets", "en-US", "US", "US:en"),
    gnews("гран при Китая билеты продажа", "ru", "RU", "RU:ru"),
    "https://www.reddit.com/r/formula1/search.rss?q=china+tickets&restrict_sr=1&sort=new&t=month",
] + EXTRA_FEEDS

CHINA  = ("china", "chinese", "shanghai", "上海", "中国", "кита", "шанха")
TICKET = ("ticket", "门票", "开票", "开售", "售票", "购票", "билет", "продаж")
HOT    = ("on sale", "go on sale", "sales open", "sale starts", "开售", "开票", "预售",
          "售票时间", "购票时间", "старт продаж", "стартовали продаж", "начались продаж",
          "открылась продаж", "поступили в продаж")

def ln(t): return t.split("}")[-1]

def pdate(s):
    if not s: return None
    s = s.strip()
    try:
        d = parsedate_to_datetime(s)
        if d: return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except Exception: pass
    try: return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception: return None

def clean(t):
    return html.unescape(re.sub(r"<[^>]+>", "", t or "")).strip()

def parse_feed(raw):
    out = []
    try: root = ET.fromstring(raw)
    except Exception: return out
    for el in root.iter():
        if ln(el.tag) not in ("item", "entry"): continue
        title, link, date = "", "", None
        for ch in el:
            n = ln(ch.tag)
            if n == "title": title = clean(ch.text)
            elif n == "link":
                href = ch.get("href") or (ch.text or "").strip()
                if href and ch.get("rel") in (None, "alternate") and not link: link = href
            elif n in ("pubDate", "published", "updated") and date is None: date = pdate(ch.text)
        if title: out.append({"title": title, "link": link, "date": date})
    return out

def key(t): return hashlib.sha1(re.sub(r"\W+", "", t.lower()).encode()).hexdigest()[:16]

def classify(text):
    t = text.lower()
    if not (any(c in t for c in CHINA) and any(k in t for k in TICKET)): return 0
    return 2 if (any(h in t for h in HOT) or YEAR in t) else 1

def send(text):
    sent = False
    if TG_TOKEN and TG_CHAT:
        data = urllib.parse.urlencode({"chat_id": TG_CHAT, "text": text,
                                       "parse_mode": "HTML", "disable_web_page_preview": "true"}).encode()
        try:
            http(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data=data); sent = True
        except Exception as e: print("telegram fail:", e)
    if NTFY_TOPIC:
        try:
            http("https://ntfy.sh/" + NTFY_TOPIC, data=text.encode("utf-8"),
                 headers={"Title": "F1 China tickets", "Priority": "high"}); sent = True
        except Exception as e: print("ntfy fail:", e)
    return sent

def main():
    now = datetime.now(timezone.utc)
    first = not os.path.exists(STATE_FILE)
    st = json.load(open(STATE_FILE, encoding="utf-8")) if not first else {}
    seen, pages = st.get("seen", {}), st.get("pages", {})
    alerts, ok, fail = [], 0, 0

    for url in FEEDS:
        try:
            items = parse_feed(http(url)); ok += 1
        except Exception as e:
            fail += 1; print("feed fail:", url, e); continue
        for it in items:
            if it["date"] and now - it["date"] > timedelta(hours=MAX_AGE_H): continue
            lvl = classify(it["title"])
            k = key(it["title"])
            if not lvl or k in seen: continue
            seen[k] = now.isoformat()
            if not first: alerts.append((lvl, it))

    for url in WATCH_URLS:
        try:
            raw = http(url).decode("utf-8", "ignore")
            txt = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
            txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", txt))
            h = hashlib.sha1(txt.encode()).hexdigest()
            old = pages.get(url)
            pages[url] = h
            if old and old != h and not first:
                lvl = 2 if classify(txt) == 2 else 1
                alerts.append((lvl, {"title": "Изменилась страница: " + url, "link": url}))
        except Exception as e:
            print("page fail:", url, e)

    alerts.sort(key=lambda a: -a[0])
    if alerts:
        lines = ["🏁 <b>Похоже, движуха по билетам на ГП Китая!</b>"]
        for lvl, it in alerts[:6]:
            mark = "🔥" if lvl == 2 else "👀"
            lines.append(f'{mark} <a href="{html.escape(it["link"] or "")}">{html.escape(it["title"])}</a>')
        lines.append("\nПроверь 久事体育 в Alipay / WeChat 公众号 久事体育")
        send("\n".join(lines))

    # не даём себе умереть молча
    if ok == 0 and st.get("last_err", "")[:10] != now.date().isoformat():
        send("⚠️ F1-вотчер: все источники недоступны, проверь запуск.")
        st["last_err"] = now.isoformat()
    if now.weekday() == 0 and st.get("last_beat", "")[:10] != now.date().isoformat():
        send(f"✅ F1-вотчер жив. Источников ок: {ok}, ошибок: {fail}. Новостей по билетам пока нет.")
        st["last_beat"] = now.isoformat()
    if first:
        send("🚀 F1-вотчер запущен. Текущие новости помечены как прочитанные, дальше — только новое.")

    cutoff = (now - timedelta(days=60)).isoformat()
    st["seen"] = {k: v for k, v in seen.items() if v > cutoff}
    st["pages"] = pages
    st["last_run"] = now.isoformat()
    json.dump(st, open(STATE_FILE, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"done: feeds ok={ok} fail={fail}, alerts={len(alerts)}")

if __name__ == "__main__":
    main()
