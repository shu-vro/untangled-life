"""LLM calls through the local OpenAI-compatible server (OPENAI_BASE_URL / OPENAI_API_KEY)."""
import logging
import re
from datetime import datetime
from pathlib import Path

from openai import OpenAI

from telegram_send import esc

log = logging.getLogger("summarise")
_client = None
ABOUT_ME = Path(__file__).with_name("about_me.md")

FORMAT = """FORMAT: Markdown, rendered in Telegram. Write normal text — do NOT backslash-escape anything yourself.
Available: **bold**, *italic*, __underline__, ~~strike~~, ||spoiler||, `code`, [text](URL), "> " quote lines, "- " bullets.
No tables, no HTML, no # headings. A quote longer than 3 lines shows collapsed (tap to expand).
Never paste a raw URL: link it, e.g. [open ↗](URL).
Section header = emoji + **bold** on its own line, one blank line between sections.
Make it fun to read: warm, a little witty, like a sharp friend catching me up — but every fact must come from the input,
no invented details, no fluff. Messages may be Bangla or English; write in English, keep names as written."""

BRIEFING_RULES = """You write my personal briefing, delivered on Telegram.
Start with ONE short *italic* opener line that sums up the vibe of what's waiting for me.
Then sections, skipping empty ones, in this order:
🚨 **Urgent** — deadlines within 48h, direct questions to me, anything tagged IMPORTANT. Put the time/deadline in __underline__.
🎂 **Birthdays** — everyone from [Facebook] records, all names, never skipped or moved to minor stuff.
🎓 **Classroom**   📧 **Gmail**   💬 **WhatsApp**   💭 **Messenger**   🌐 **Websites**
Item shape: - **Who or which group** — what happened, one lively line (two max). [open ↗](LINK)
Merge duplicates (e.g. a Classroom post and its notification email become one item).
Low-value noise (promos, nickname changes, deleted messages, calls, bare media) goes at the very end in ONE quote:
> 🗂 **Minor stuff**
> - …
Do not write a summary count or footer; I add that.
""" + FORMAT

QA_RULES = """Answer my question using only the records below (my messages, emails, Classroom posts, website changes).
Lead with the direct answer in **bold**, then any detail. Cite each fact like *(WhatsApp · RUET CSE 22 B · 1 Dec)*
and link the source with [open ↗](URL) when there is a link. If the records don't contain the answer,
say so plainly. Keep it short.
Group chats are terse and mix Bangla, Banglish and English: read "kal"/"kalke"/"কাল", "Sat-", "আগামী শনিবার" relative to
that message's own date, and know student shorthand (CT = class test, lab final, viva).
""" + FORMAT

WEEKLY_RULES = """Write my weekly review for Telegram. Opener: one *italic* line on how the week went.
Sections: 📅 **This week** (main things, grouped by source), ⏭ **Coming up** (next 7 days, dates in __underline__),
🧐 **Not followed up** (messages that asked me something or tasks I may have missed — say it's a best guess).
Keep it tight.
""" + FORMAT


def client():
    global _client
    _client = _client or OpenAI()
    return _client


def pick(cfg, kind):
    want = cfg["llm"].get(kind, "auto")
    if want != "auto":
        return want
    return client().models.list().data[0].id


def chat(cfg, kind, system, user):
    # read every call so edits apply without a restart; first in the prompt so it stays a cacheable prefix
    if ABOUT_ME.exists():
        system = f"About me (use this to judge what matters to me):\n{ABOUT_ME.read_text(encoding="utf-8").strip()}\n\n{system}"
    r = client().chat.completions.create(
        model=pick(cfg, kind), temperature=0.2,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
    out = re.sub(r"<think>.*?</think>", "", r.choices[0].message.content or "", flags=re.S).strip()
    return safe_links(out, user)


def safe_links(out, source):
    """Keep only links whose URL was in the input. A crafted message could otherwise get the LLM to write
    a link that smuggles your other messages to someone else's server when you tap it."""
    return re.sub(r"\[([^\]\n]+)\]\(([^)\s]+)\)", lambda m: m[0] if m[2] in source else m[1], out)


def line(it, n=400):
    tags = " ".join(t for t in ["IMPORTANT" if it.get("important") else "", f"DUE {it['due']}" if it.get("due") else ""] if t)
    text = (it.get("text") or "").replace("\n", " ")[:n]
    return f"[{it['source']}] {it['title']} | {it.get('ts', '')} | {text} | {it.get('link') or ''}" + (f" | tags: {tags}" if tags else "")


def footer(items, checked, failures):
    s = f"*✅ Checked {esc(', '.join(checked) or 'nothing')} · {len(items)} new*"
    return s + ("\n⚠️ **Problems:** " + esc("; ".join(failures)) if failures else "")


def plain(items):
    return "\n".join("- " + esc(line(i, 200)) for i in items) or "Nothing new."


def header():
    now = datetime.now()
    mood = "☀️ **Morning briefing**" if now.hour < 12 else "🌤 **Afternoon briefing**" if now.hour < 17 else "🌙 **Evening briefing**"
    return f"{mood} · {now.strftime('%a %d %b, %H:%M')}\n\n"


def briefing(cfg, items, checked, failures):
    head = header()
    if not items:
        return head + "*All quiet. Nothing new since last time 🍵*\n\n" + footer(items, checked, failures)
    try:
        body = chat(cfg, "briefing_model", BRIEFING_RULES,
                    f"Now: {datetime.now().astimezone().isoformat()}\nNew items:\n" + "\n".join(map(line, items)))
    except Exception as e:  # LLM down → still deliver the raw list
        log.warning("LLM failed: %s", e)
        body, failures = plain(items), failures + ["LLM summary failed (raw list instead)"]
    return head + body + "\n\n" + footer(items, checked, failures)


def answer(cfg, question, recent, older=()):
    if not recent and not older:
        return "🤷 *I found nothing about that in what I have stored.*"
    # stable part first (records, oldest first), changing part last: keeps the prompt prefix cacheable
    older = "\n\nOlder records that matched the question's words:\n" + "\n".join(line(r, 600) for r in older) if older else ""
    return chat(cfg, "qa_model", QA_RULES,
                "Records from the last two weeks, oldest first:\n" + "\n".join(line(r, 600) for r in recent) + older
                + f"\n\nToday: {datetime.now():%A %Y-%m-%d}\nQuestion: {question}")


def weekly(cfg, items, upcoming):
    return chat(cfg, "weekly_model", WEEKLY_RULES,
                f"Today: {datetime.now():%A %Y-%m-%d}\nItems this week:\n" + "\n".join(line(i, 200) for i in items[-300:])
                + "\n\nUpcoming deadlines:\n" + ("\n".join(line(u, 100) for u in upcoming) or "none"))


if __name__ == "__main__":
    src = "x | https://mail.google.com/mail/u/0/#all/1"
    assert safe_links("[open ↗](https://mail.google.com/mail/u/0/#all/1)", src) == "[open ↗](https://mail.google.com/mail/u/0/#all/1)"
    assert safe_links("[click](https://evil.example/?d=secret)", src) == "click"
    print("summarise ok")
