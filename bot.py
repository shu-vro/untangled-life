"""Telegram bot: answers questions and commands, only from your own chat id."""
import logging
import re
import time

import db
import summarise
import telegram_send as tg
from telegram_send import esc

log = logging.getLogger("bot")

HELP = """🤖 **What I can do**

⚡ /brief — run a briefing right now
🍽 /meal — is tomorrow's meal token bought?
🎂 /birthday — whose birthday is today?

🌐 **Websites**
/sites — list them
`/addsite URL` — report changes in the briefing
`/addsite URL watch [CSS selector]` — ping me the moment that page (or part) changes
`/rmsite URL` — stop checking

⭐ **Important people**
/important — list keywords
`/addimportant WORD` · `/rmimportant WORD`

💡 Anything else is a question, e.g. *what did my teacher say about the exam?*"""


def important_terms(cfg):
    return db.get("important_terms", cfg["important"]["terms"])


def handle(cfg, text, events):
    cmd, _, arg = text.strip().partition(" ")
    cmd, arg = cmd.lower().split("@")[0], arg.strip()
    if cmd in ("/start", "/help"):
        return HELP
    if cmd == "/brief":
        events["brief"].set()
        return "⚡ *On it — briefing coming up…*"
    if cmd in ("/birthday", "/birthdays"):
        events["birthday"].set()  # the main loop owns the browser
        return "🎂 *Checking Facebook…*"
    if cmd == "/meal" or re.search(r"\b(meal|token|dining|lunch|dinner)\b", text, re.I):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        from fetchers import dining
        return dining.report(datetime.now(ZoneInfo(cfg["timezone"])).date())[1]
    if cmd == "/sites":
        rows = [f"{'👁' if s['watch'] else '▸'} {esc(s['url'])}" + (f"  `{s['selector']}`" if s["selector"] else "")
                for s in db.sites()]
        return ("🌐 **Websites** *(👁 = watched)*\n" + "\n".join(rows)) if rows else \
            "🌐 No websites yet. Add one with `/addsite URL`"
    if cmd == "/addsite":
        parts = arg.split(maxsplit=2)
        if not parts or not re.match(r"https?://", parts[0]):
            return "Usage: `/addsite https://example.com [watch] [CSS selector]`"
        watch = len(parts) > 1 and parts[1].lower() == "watch"
        selector = parts[2] if watch and len(parts) > 2 else None
        db.add_site(parts[0], watch, selector)
        return f"✅ Added {esc(parts[0])}" + (" — 👁 **watching** it" if watch else "")
    if cmd == "/rmsite":
        return "🗑 Removed." if db.remove_site(arg) else "🤔 Not in the list. See /sites"
    if cmd == "/important":
        return "⭐ **Important keywords** *(matched against chat / sender names)*\n" + \
            " · ".join(f"`{t}`" for t in important_terms(cfg))
    if cmd in ("/addimportant", "/rmimportant") and arg:
        terms = [t for t in important_terms(cfg) if t.lower() != arg.lower()]
        db.put("important_terms", terms + [arg] if cmd == "/addimportant" else terms)
        return "⭐ Now: " + " · ".join(f"`{t}`" for t in important_terms(cfg))
    if cmd.startswith("/"):
        return HELP
    return ask(cfg, text)


RECENT_DAYS = 14


def ask(cfg, question):
    """Everything from the last RECENT_DAYS goes to the LLM, so it does the understanding ("CT" = class test,
    "Sat" = tomorrow, Bangla). Keyword search only reaches further back."""
    since = time.time() - RECENT_DAYS * 86400
    # rowid order is insert order: new messages only append, so the prompt prefix stays cacheable
    # ponytail: no size cap; ~700 items/15k tokens now, cap or trim old groups if it outgrows the context
    recent = db.rows("select rowid, * from items where seen_at > ? order by rowid", since)
    words = {w for w in re.findall(r"\w{3,}", question.lower())} - STOP
    older = db.search(" OR ".join(f'"{w}"' for w in words), 30) if words else []
    older = [r for r in older if r["seen_at"] <= since]
    return summarise.answer(cfg, question, recent, older)


STOP = {"what", "did", "the", "about", "who", "when", "say", "said", "any", "and", "for", "was", "has", "have",
        "does", "from", "with", "this", "that", "there", "tell"}


def loop(cfg, events):
    me = str(cfg["telegram"]["chat_id"])
    offset = db.get("tg_offset")
    while True:
        try:
            for u in tg.updates(offset):
                offset = u["update_id"] + 1
                db.put("tg_offset", offset)
                m = u.get("message") or {}
                if str(m.get("chat", {}).get("id")) != me or not m.get("text"):
                    continue  # ignore everyone else
                try:
                    reply = handle(cfg, m["text"], events)
                except Exception as e:
                    log.exception("bot command failed")
                    reply = f"😵 Sorry, that failed: `{type(e).__name__}`"
                tg.send(reply, me)
        except Exception as e:
            log.warning("telegram poll: %s", e)
            time.sleep(15)
