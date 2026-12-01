"""WhatsApp Web: read unread chats from the chat list only.

Opening a chat would mark it read, so this never clicks anything: it reads the
sidebar (chat name, last-message preview, time, unread badge) and nothing else.
"""
import hashlib

from browser import LoginRequired, pause

URL = "https://web.whatsapp.com/"
SEL = {  # fix here when WhatsApp changes its layout
    "chat_list": "#pane-side",
    "row": "#pane-side [role='row'], #pane-side [role='listitem']",
    "logged_out": "canvas[aria-label*='Scan' i], [data-ref], a[href*='whatsapp.com/download']",
}
READ_ROW = """rows => rows.map(r => ({
  name: r.querySelector('span[title]')?.getAttribute('title') || '',
  lines: r.innerText.split('\\n').map(s => s.trim()).filter(Boolean),
  unread: r.querySelector('[aria-label*="unread" i]')?.getAttribute('aria-label') || '',
}))"""


def fetch(br, cfg):
    page = br.page(URL)
    try:
        page.wait_for_selector(f"{SEL['chat_list']}, {SEL['logged_out']}", timeout=90000)
    except Exception:
        raise RuntimeError("WhatsApp page did not load")
    if not page.query_selector(SEL["chat_list"]):
        raise LoginRequired("WhatsApp")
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
