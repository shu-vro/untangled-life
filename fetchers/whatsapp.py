"""WhatsApp Web, read-only.

fetch():   unread chats from the sidebar (name, last-message preview, time, unread badge).
history(): full recent messages, but ONLY from chats with no unread badge — you've already
           read those, so opening them marks nothing. A chat with unread messages is never
           opened; its history gets picked up after you've read it yourself.
"""
import hashlib
import time
from datetime import datetime

import db
from browser import LoginRequired, pause

URL = "https://web.whatsapp.com/"
SEL = {  # fix here when WhatsApp changes its layout
    "chat_list": "#pane-side",
    "row": "#pane-side [role='row'], #pane-side [role='listitem']",
    "logged_out": "canvas[aria-label*='Scan' i], [data-ref], a[href*='whatsapp.com/download']",
    "unread": "[aria-label*='unread' i]",
    "open_chat": "#main",
    "message": "#main [data-pre-plain-text]",  # attr = "[6:05 PM, 12/1/2026] Sender: "
    "message_text": ".selectable-text",
}
READ_MESSAGES = """sel => [...document.querySelectorAll(sel)].map(m => ({
  id: m.closest('[data-id]')?.getAttribute('data-id') || '',
  pre: m.getAttribute('data-pre-plain-text') || '',
  text: (m.querySelector('.selectable-text') || m).innerText.trim(),
}))"""
SCROLL_UP = """sel => { let e = document.querySelector(sel);
  while (e && !(e.scrollHeight > e.clientHeight + 50 && getComputedStyle(e).overflowY !== 'visible')) e = e.parentElement;
  if (e) e.scrollTop = 0; }"""
READ_ROW = """rows => rows.map(r => ({
  name: r.querySelector('span[title]')?.getAttribute('title') || '',
  lines: r.innerText.split('\\n').map(s => s.trim()).filter(Boolean),
  unread: r.querySelector('[aria-label*="unread" i]')?.getAttribute('aria-label') || '',
}))"""


def _open(br):
    page = br.page(URL)
    try:
        page.wait_for_selector(f"{SEL['chat_list']}, {SEL['logged_out']}", timeout=90000)
    except Exception:
        raise RuntimeError("WhatsApp page did not load")
    if not page.query_selector(SEL["chat_list"]):
        raise LoginRequired("WhatsApp")
    return page


def _when(pre):
    """'[6:05 PM, 12/1/2026] Rafi: ' → (iso time or raw, sender)."""
    stamp, _, sender = pre.partition("] ")
    try:
        ts = datetime.strptime(stamp.lstrip("["), "%I:%M %p, %m/%d/%Y").isoformat()
    except ValueError:
        ts = stamp.lstrip("[")
    return ts, sender.rstrip(": ").strip()


def _read_chat(page, name, cfg):
    """Open one already-read chat, scroll up a few screens, return its messages, close it."""
    safe = name.replace("\\", "\\\\").replace('"', '\\"')
    row = page.locator(SEL["row"]).filter(has=page.locator(f'span[title="{safe}"]')).first
    if row.locator(SEL["unread"]).count():
        return []  # never open a chat with unread messages: that would mark them read
    row.click()
    page.wait_for_selector(SEL["message"], timeout=20000)
    seen = {}
    try:
        for _ in range(cfg.get("history_scrolls", 4) + 1):
            pause(1.5, 3)
            for m in page.evaluate(READ_MESSAGES, SEL["message"]):  # list is virtualised: collect every step
                if m["id"] and m["text"] and m["pre"].startswith("["):  # skip list bullets inside a message
                    seen[m["id"]] = m
            page.evaluate(SCROLL_UP, SEL["message"])
    finally:
        page.keyboard.press("Escape")  # close the chat so nothing new gets "seen" while it sits open
    items = []
    for mid, m in seen.items():
        ts, sender = _when(m["pre"])
        items.append({"source": "WhatsApp", "uid": "msg:" + mid, "title": name, "ts": ts, "link": URL,
                      "text": f"{sender}: {m['text']}"[:3000], "meta": {"history": True}})
    return items


def history(br, cfg):
    """Messages from recent already-read chats whose last message changed since the previous read."""
    page = _open(br)
    pause()
    rows = page.eval_on_selector_all(SEL["row"], READ_ROW)[: cfg.get("history_chats", 15)]
    total = 0
    for r in rows:
        if not r["name"] or r["unread"]:
            continue
        sig = hashlib.sha1("\n".join(r["lines"]).encode()).hexdigest()
        if db.get("wa_hist:" + r["name"]) == sig:
            continue  # nothing new since last time
        try:
            items = _read_chat(page, r["name"], cfg)
        except Exception:
            page.keyboard.press("Escape")
            continue
        total += db.save(items, done=("briefed", "pinged"))  # already read by you: searchable, not news
        db.put("wa_hist:" + r["name"], sig)
        time.sleep(2)
    return total


def fetch(br, cfg):
    page = _open(br)
    pause()
    items = []
    for r in page.eval_on_selector_all(SEL["row"], READ_ROW)[: cfg.get("max_chats", 20)]:
        if not r["unread"] or not r["name"]:
            continue
        rest = [s for s in r["lines"] if s != r["name"] and not s.isdigit() and "unread message" not in s.lower()]
        when = rest[0] if rest else ""
        preview = " ".join(rest[1:]) if len(rest) > 1 else ""
        items.append({
            "source": "WhatsApp", "title": r["name"], "text": preview, "ts": when, "link": URL,
            "uid": r["name"] + "|" + hashlib.sha1(preview.encode()).hexdigest()[:12],
            "meta": {"unread": r["unread"]},
        })
    return items
