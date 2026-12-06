#!/usr/bin/env python3
"""
LZ uptime monitor: checks ligazakon.net pages and sends alerts to Telegram.

Only the Python standard library is needed. Settings:
  TG_BOT_TOKEN   bot token from @BotFather
  TG_CHAT_ID     your chat id (or a group chat id)
  CHECK_SECRET   (optional) value of the X-Monitor-Key header that Cloudflare lets through
State is kept in state.json next to the script, so you get one alert per
outage, a reminder every REMIND_MIN minutes, and a "back up" message.
"""
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "urls.json")
STATE = os.path.join(HERE, "state.json")

TIMEOUT = 20          # seconds per request
RETRIES = 3           # a page counts as down only if every attempt fails
RETRY_PAUSE = 10      # seconds between attempts
SLOW_SEC = 8          # slower than this is a warning, not an outage
REMIND_MIN = 30       # repeat the alert while the page is still down
KYIV = timezone(timedelta(hours=2))

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 LZ-Uptime-Monitor")


def now():
    return datetime.now(KYIV).strftime("%d.%m %H:%M")


def check(page):
    """One request. Returns (ok, reason, seconds)."""
    headers = {"User-Agent": UA, "Accept": "text/html", "Accept-Language": "uk-UA,uk;q=0.9"}
    if os.environ.get("CHECK_SECRET"):
        headers["X-Monitor-Key"] = os.environ["CHECK_SECRET"]
    req = urllib.request.Request(page["url"], headers=headers)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT, context=ssl.create_default_context()) as r:
            body = r.read(2_000_000).decode("utf-8", "ignore")
            sec = time.time() - t0
            code = r.status
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}", time.time() - t0
    except Exception as e:  # timeout, DNS, SSL, connection refused
        return False, type(e).__name__ + ": " + str(e)[:120], time.time() - t0

    if code != 200:
        return False, f"HTTP {code}", sec
    if len(body) < page.get("min_bytes", 5000):
        return False, f"page too small ({len(body)} bytes)", sec
    must = page.get("must_contain")
    if must and must not in body:
        return False, f"text '{must}' not on page", sec
    return True, f"{sec:.1f}s", sec


def check_with_retries(page):
    reason, sec = "", 0.0
    for i in range(RETRIES):
        ok, reason, sec = check(page)
        if ok:
            return True, reason, sec
        if i < RETRIES - 1:
            time.sleep(RETRY_PAUSE)
    return False, reason, sec


def tg(text):
    token, chat = os.environ.get("TG_BOT_TOKEN"), os.environ.get("TG_CHAT_ID")
    if not token or not chat:
        print("[no TG_BOT_TOKEN/TG_CHAT_ID] " + text)
        return
    data = urllib.parse.urlencode({"chat_id": chat, "text": text, "parse_mode": "HTML",
                                   "disable_web_page_preview": "true"}).encode()
    try:
        urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=15)
    except Exception as e:
        print("Telegram error:", e, file=sys.stderr)


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def main():
    pages = load(CONFIG, [])
    state = load(STATE, {})
    t = time.time()

    if "--test" in sys.argv:
        tg("✅ LZ monitor connected. Alerts will come to this chat.")

    for p in pages:
        if "ВСТАВИТИ" in p["url"]:
            continue
        ok, reason, sec = check_with_retries(p)
        s = state.get(p["url"], {"down_since": None, "last_alert": 0, "slow": False})
        name = p["name"]
        print(f"{now()} {'OK ' if ok else 'DOWN'} {name}: {reason}")

        if not ok:
            if s["down_since"] is None:
                s["down_since"], s["last_alert"] = t, t
                tg(f"🔴 <b>{name} не працює</b>\n{p['url']}\nПричина: {reason}\nЧас: {now()}")
            elif t - s["last_alert"] >= REMIND_MIN * 60:
                mins = int((t - s["down_since"]) / 60)
                s["last_alert"] = t
                tg(f"🔴 <b>{name} досі не працює</b> ({mins} хв)\n{p['url']}\nПричина: {reason}")
        else:
            if s["down_since"] is not None:
                mins = max(1, int((t - s["down_since"]) / 60))
                tg(f"🟢 <b>{name} знову працює</b>\n{p['url']}\nНе працювала ~{mins} хв · відповідь {sec:.1f}s")
            s["down_since"] = None
            slow = sec > SLOW_SEC
            if slow and not s.get("slow"):
                tg(f"🟡 <b>{name} відповідає повільно</b>: {sec:.1f}s\n{p['url']}")
            s["slow"] = slow
        state[p["url"]] = s

    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
