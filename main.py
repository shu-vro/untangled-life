"""Daily briefing: fetch → store → summarise → Telegram.

  python main.py --dry-run        fetch and print the briefing; send nothing, mark nothing
  python main.py --once           fetch, print, then send to Telegram
  python main.py --serve          long-running: schedule, catch-up, alerts, Telegram bot
  python main.py --google-login [account]
  python main.py --browser-login  open a window to log in to WhatsApp / Messenger / Facebook
"""
import argparse
import os
import logging
import re
import socket
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dotenv import load_dotenv

BASE = Path(__file__).parent
os.umask(0o077)  # db, logs, locks: readable by you only (they hold your messages)
load_dotenv(BASE / ".env", encoding="utf-8")

import bot  # noqa: E402
import db  # noqa: E402
import summarise  # noqa: E402
import telegram_send as tg  # noqa: E402
from browser import Browser, LoginRequired  # noqa: E402
from telegram_send import esc, quote  # noqa: E402
from fetchers import birthdays, classroom, dining, gmail, messenger, websites, whatsapp  # noqa: E402

(BASE / "logs").mkdir(exist_ok=True)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                    handlers=[logging.FileHandler(BASE / "logs/briefing.log", encoding="utf-8"), logging.StreamHandler()])
for noisy in ("httpx", "googleapiclient.discovery_cache"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
log = logging.getLogger("main")

cfg = yaml.safe_load((BASE / "config.yaml").read_text(encoding="utf-8"))
TZ = ZoneInfo(cfg["timezone"])
cfg["telegram"]["chat_id"] = os.environ.get("TELEGRAM_CHAT_ID") or cfg["telegram"].get("chat_id")
CHAT = cfg["telegram"]["chat_id"]
CHATS = ("whatsapp", "messenger")


if os.name == "nt":
    import msvcrt

    def flock(f, wait):
        """Exclusive lock on an open file, released when it closes. wait=False raises OSError if it is taken."""
        while True:
            try:
                return msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                if not wait:
                    raise
                time.sleep(1)
else:
    import fcntl

    def flock(f, wait):
        """Exclusive lock on an open file, released when it closes. wait=False raises OSError if it is taken."""
        fcntl.flock(f, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))


class lock:
    """Process-wide lock so scheduled runs, catch-up runs and manual runs never overlap."""

    def __enter__(self):
        self.f = open(BASE / ".run.lock", "w")
        flock(self.f, wait=True)

    def __exit__(self, *exc):
        self.f.close()


def is_important(item):
    title = item.get("title") or ""
    return any(re.search(rf"\b{re.escape(t)}s?\b", title, re.I) for t in bot.important_terms(cfg))


def _wa_history(br):
    """Store full messages of already-read chats for Q&A. Saves itself; adds nothing to the briefing."""
    if cfg["whatsapp"].get("history_chats", 0):
        log.info("whatsapp history: %d new messages", whatsapp.history(br, cfg["whatsapp"]))
    return []


def collect(names):
    """Run the given fetchers, store results. Returns (checked, failures). Never raises."""
    checked, failures, hours = [], [], cfg["lookback_hours"]
    calls = {
        "classroom": lambda br: classroom.fetch(cfg["google"] | {"account": cfg["google"]["classroom_account"]}, hours),
        "gmail": lambda br: gmail.fetch({"account": cfg["google"]["gmail_account"]}, hours),
        "whatsapp": lambda br: whatsapp.fetch(br, cfg["whatsapp"]) + _wa_history(br),
        "messenger": lambda br: messenger.fetch(br, cfg["messenger"]),
        "birthdays": birthdays.fetch,
    }
    names = [n for n in names if cfg["sources"].get(n)]
    br = None
    try:
        for n in names:
            try:
                if n == "websites":
                    items, bad = websites.fetch(watch=False)  # watched sites belong to run_watch
                    failures += [f"website {b}" for b in bad]
                else:
                    if n in (*CHATS, "birthdays") and br is None:
                        br = Browser(cfg["browser"]).__enter__()
                    items = calls[n](br)
                new = db.save(items)
                checked.append({"whatsapp": "WhatsApp", "gmail": "Gmail"}.get(n, n.capitalize()))
                log.info("%s: %d fetched, %d new", n, len(items), new)
            except LoginRequired as e:
                failures.append(f"please log in again to {e}")
            except Exception as e:
                log.exception("%s failed", n)
                failures.append(f"{n.capitalize()} failed ({type(e).__name__}: {str(e)[:120]})")
    finally:
        if br:
            br.__exit__()
    return checked, failures


def with_flags(rows):
    for r in rows:
        r["important"] = is_important(r)
    return rows


def run_briefing(send=True):
    with lock():
        checked, failures = collect(["classroom", "gmail", "whatsapp", "messenger", "birthdays", "websites"])
        items = with_flags(db.pending("briefed"))
        text = summarise.briefing(cfg, items, checked, failures)
        if not send or sys.stdout.isatty():  # under launchd stdout is a log file: keep messages out of it
            print(text)
        if send:
            tg.send(text, CHAT)
            db.mark(items, "briefed")
            db.put("last_run", time.time())
        return text


def run_important():
    with lock():
        _, failures = collect(list(CHATS))
        todo = db.pending("pinged")
        for it in with_flags(todo):
            if it["important"] and db.get("ping_ready"):
                tg.send(f"🔔 **{esc(it['title'])}** · *{esc(it['source'])}, {esc(it['ts'])}*\n"
                        f"{quote(it['text'])}"
                        + (f"\n[open ↗]({it['link']})" if it.get("link") else ""), CHAT)
        db.mark(todo, "pinged")
        db.put("ping_ready", True)  # first run only learns what already exists, so no ping flood
        for f in failures:
            if "log in" in f and db.get("warned:" + f, 0) < time.time() - 86400:  # nag at most daily
                tg.send(f"⚠️ **Heads up:** {esc(f)}", CHAT)
                db.put("warned:" + f, time.time())


def run_watch():
    items, _ = websites.fetch(watch=True)
    db.save(items)
    for it in items:
        tg.send(f"👁 **Page changed** · [{esc(it['link'])}]({it['link']})\n\n"
                f"**What changed**\n{quote(it['text'][:1200])}\n\n"
                f"**Before**\n{quote(it['meta']['old'][-700:])}\n\n"
                f"**Now**\n{quote(it['meta']['new'][-700:])}", CHAT)


def run_deadlines():
    with lock():
        collect(["classroom"])
        if cfg["deadlines"]["calendar"] and cfg["sources"].get("classroom"):
            classroom.sync_calendar(cfg["google"])
    now = datetime.now(timezone.utc)
    soon = now + timedelta(hours=cfg["deadlines"]["remind_hours_before"])
    todo = [r for r in db.pending("reminded", "due is not null") if datetime.fromisoformat(r["due"]) <= soon]
    for r in todo:
        due = datetime.fromisoformat(r["due"])
        if due > now:
            tg.send(f"⏰ **Deadline in {(due - now).total_seconds() / 3600:.0f}h** · __{due.astimezone(TZ):%a %d %b, %H:%M}__\n"
                    f"- {esc(r['title'])}"
                    + (f"\n[open in Classroom ↗]({r['link']})" if r["link"] else ""), CHAT)
    db.mark(todo, "reminded")


def run_weekly():
    week_ago = time.time() - 7 * 86400
    items = with_flags(db.rows("select rowid, * from items where seen_at > ? order by seen_at", week_ago))
    now = datetime.now(timezone.utc)
    upcoming = db.rows("select rowid, * from items where due > ? and due < ? order by due",
                       now.isoformat(), (now + timedelta(days=7)).isoformat())
    tg.send("📆 **Weekly review**\n\n" + summarise.weekly(cfg, items, upcoming), CHAT)


def run_dining():
    bought, text = dining.report(datetime.now(TZ).date())
    log.info("dining: tomorrow's token %s", "bought" if bought else "MISSING")
    if not bought:
        tg.send(text, CHAT)


def run_birthdays():
    """Answer /birthday. Failures are sent too, so the command never ends in silence."""
    try:
        with lock(), Browser(cfg["browser"]) as br:
            people = birthdays.fetch(br)
        text = "🎂 **Birthdays today**\n" + "\n".join(f"- [{esc(p['title'])}]({p['link']})" for p in people) \
            if people else "🎂 *No birthdays today.*"
    except LoginRequired as e:
        text = f"⚠️ Please log in again to {esc(e)}: `uv run main.py --browser-login`"
    except Exception as e:
        log.exception("birthdays failed")
        text = f"😵 Sorry, the birthday check failed: `{type(e).__name__}`"
    tg.send(text, CHAT)


def slot_due(times, last, now):
    """True if a HH:MM slot today has passed since `last` (epoch seconds)."""
    for hm in times:
        h, m = map(int, hm.split(":"))
        slot = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if now >= slot and last < slot.timestamp():
            return True
    return False


def briefing_due(now):
    last = db.get("last_run", 0)
    if time.time() - last > cfg["schedule"]["catchup_hours"] * 3600:
        return True  # computer was off / asleep through a slot
    return slot_due(cfg["schedule"]["briefing_times"], last, now)


def every(name, minutes):
    if time.time() - db.get("job:" + name, 0) >= minutes * 60:
        db.put("job:" + name, time.time())
        return True
    return False


def safely(fn, *a):
    try:
        fn(*a)
    except Exception:
        log.exception("%s failed", fn.__name__)


def online():
    try:
        socket.create_connection(("api.telegram.org", 443), timeout=5).close()
        return True
    except OSError:
        return False


def wait_until_online(slept):
    """After sleep, Wi-Fi takes a while to come back: wait for it instead of failing every source."""
    if slept:
        time.sleep(30)
    for _ in range(30):  # up to ~5 min, then run anyway and let the failures show
        if online():
            return
        time.sleep(10)
    log.warning("still offline, running anyway")


def serve():
    me = open(BASE / ".serve.lock", "w")
    try:
        flock(me, wait=False)
    except OSError:
        sys.exit("already running")
    events = {"brief": threading.Event(), "birthday": threading.Event()}
    threading.Thread(target=bot.loop, args=(cfg, events), daemon=True).start()
    log.info("serving")
    tick = time.time()
    while True:
        slept = time.time() - tick > 180
        if slept or not online():
            wait_until_online(slept)
        now = datetime.now(TZ)
        if events["birthday"].is_set():
            events["birthday"].clear()
            safely(run_birthdays)
        if events["brief"].is_set() or briefing_due(now):
            events["brief"].clear()
            safely(run_briefing)
        if every("important", cfg["important"]["interval_minutes"]):
            safely(run_important)
        if every("watch", cfg["watch_interval_minutes"]):
            safely(run_watch)
        if every("deadlines", cfg["deadlines"]["check_minutes"]):
            safely(run_deadlines)
        if cfg["dining"]["enabled"] and slot_due(cfg["dining"]["check_times"], db.get("job:dining", 0), now):
            db.put("job:dining", time.time())
            safely(run_dining)
        w = cfg["schedule"]["weekly"]
        if (now.strftime("%A").lower() == w["day"] and now.strftime("%H:%M") >= w["time"]
                and db.get("weekly_last") != str(now.date())):
            db.put("weekly_last", str(now.date()))
            safely(run_weekly)
        tick = time.time()  # the wait below normally takes 60 s; much longer means the Mac slept through it
        for _ in range(60):  # wake early when /brief or /birthday arrives
            if any(e.is_set() for e in events.values()):
                break
            time.sleep(1)


def browser_login():
    print("Waiting for any current run to finish…")
    with lock(), Browser(cfg["browser"], headless=False) as br:
        for name, url in (("whatsapp", whatsapp.URL), ("messenger", cfg["messenger"]["url"]),
                          ("birthdays", birthdays.URL)):
            if cfg["sources"].get(name):
                br.page(url)
        input("Log in on each tab, wait for your chats and birthdays to appear, then press Enter here to save and close. ")


def seed():
    if not db.get("seeded"):
        for s in cfg.get("websites") or []:
            s = {"url": s} if isinstance(s, str) else s
            db.add_site(s["url"], s.get("watch", False), s.get("selector"))
        db.put("seeded", True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--once", action="store_true")
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--serve", action="store_true")
    g.add_argument("--weekly", action="store_true", help="send the weekly review now")
    g.add_argument("--meal", action="store_true", help="print whether tomorrow's meal token is bought")
    g.add_argument("--birthdays", action="store_true", help="print whose birthday is today on Facebook")
    g.add_argument("--google-login", nargs="?", const="main", metavar="ACCOUNT")
    g.add_argument("--browser-login", action="store_true", help="log in to WhatsApp / Messenger / Facebook in a window")
    a = ap.parse_args()
    seed()
    if a.google_login:
        import gauth
        gauth.creds(a.google_login, interactive=True)
        print(f"Saved token_{a.google_login}.json")
    elif a.browser_login:
        browser_login()
    elif a.serve:
        serve()
    elif a.weekly:
        run_weekly()
    elif a.meal:
        print(dining.report(datetime.now(TZ).date())[1])
    elif a.birthdays:
        try:
            with lock(), Browser(cfg["browser"]) as br:
                print("\n".join(f"{i['title']}  {i['link']}" for i in birthdays.fetch(br)) or "No birthdays today.")
        except LoginRequired as e:
            sys.exit(f"Not logged in to {e}. Run: uv run main.py --browser-login")
    else:
        run_briefing(send=a.once)
