"""Messenger: read unread conversations from the chat list only.

Opening a conversation would mark it seen, so this never clicks: it reads the
sidebar rows (name, preview, time) and the "Unread message:" marker.
"""
import hashlib

from browser import LoginRequired, pause

SEL = {  # fix here when Messenger changes its layout
    "row": "a[href*='/t/'][aria-label], a[href*='/e2ee/t/'][aria-label]",
    "logged_out": "input[name='email'], input[name='pass'], #loginbutton",
}
UNREAD = "Unread message:"
NOISE = {"Active now", "·", UNREAD}
READ_ROW = """rows => rows.map(r => ({
  href: r.href,
  name: r.getAttribute('aria-label').replace(/^Group chat: /, ''),
  lines: r.innerText.split('\\n').map(s => s.trim()).filter(Boolean),
  when: [...r.querySelectorAll('[aria-label$=" ago"]')].map(e => e.getAttribute('aria-label'))[0] || '',
}))"""


def fetch(br, cfg):
    page = br.page(cfg.get("url", "https://www.messenger.com/"))
    try:
        page.wait_for_selector(f"{SEL['row']}, {SEL['logged_out']}", timeout=90000)
    except Exception:
        raise RuntimeError("Messenger page did not load")
    if page.query_selector(SEL["logged_out"]) or "login" in page.url:
        raise LoginRequired("Messenger")
    pause()
    items = []
    for r in page.eval_on_selector_all(SEL["row"], READ_ROW)[: cfg.get("max_chats", 20) + 2]:
        if r["href"].rstrip("/").endswith("/t") or UNREAD not in r["lines"]:
            continue  # "Chats" header link, or already read
        body = [s for s in r["lines"] if s not in NOISE and s != r["name"]]
        if body and len(body[-1]) <= 4:  # trailing "56m" / "2h"
            body = body[:-1]
        preview = " ".join(body)[:1000]
        items.append({
            "source": "Messenger", "title": r["name"], "text": preview, "ts": r["when"], "link": r["href"],
            "uid": r["href"] + "|" + hashlib.sha1(preview.encode()).hexdigest()[:12],
        })
    return items
