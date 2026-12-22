"""Messenger: read unread conversations from the chat list only.

Opening a conversation would mark it seen, so this never clicks: it reads the
sidebar rows (name, preview, time) and the "Unread message:" marker.
"""
import hashlib
import time

from browser import LoginRequired, pause

SEL = {  # fix here when Messenger changes its layout
    "row": "a[href*='/t/']:not([href$='/t/'])",  # not the "Chats" header link
    "logged_out": "input[name='email'], input[name='pass'], #loginbutton",
}
UNREAD = "Unread message:"
GROUP = "Group chat: "
READ_ROW = """rows => rows.map(r => ({
  href: r.href,
  lines: r.innerText.split('\\n').map(s => s.trim()).filter(Boolean),
  when: [...r.querySelectorAll('[aria-label$=" ago"]')].map(e => e.getAttribute('aria-label'))[0] || '',
}))"""


def parse(lines):
    """(name, preview) of an unread row, or None if it is already read.
    Row text: ["Active now"], ["Group chat: NAME"], NAME, "Unread message:", preview…, "·", "45m"."""
    if UNREAD not in lines:
        return None
    at = lines.index(UNREAD)
    head = [s for s in lines[:at] if s != "Active now"]
    name = head[0].removeprefix(GROUP) if head else ""
    body = [s for s in lines[at + 1:] if s != "·"]
    if body and len(body[-1]) <= 4 and "·" in lines[at:]:  # trailing "56m" / "2h"
        body = body[:-1]
    return name, " ".join(body)[:1000]


def _wait_for_list(page, want):
    """Rows trickle in over ~20 s: wait until there are enough, or none were added for 8 s."""
    count, grew, end = 0, time.time(), time.time() + 45
    while time.time() < end and time.time() - grew < 8:
        n = page.locator(SEL["row"]).count()
        if n >= want:
            return
        if n > count:
            count, grew = n, time.time()
        page.wait_for_timeout(1000)


def fetch(br, cfg):
    page = br.page(cfg.get("url", "https://www.messenger.com/"))
    try:
        page.wait_for_selector(f"{SEL['row']}, {SEL['logged_out']}", timeout=90000)
    except Exception:
        raise RuntimeError("Messenger chat list did not load (page layout changed?)")
    if page.query_selector(SEL["logged_out"]) or "login" in page.url:
        raise LoginRequired("Messenger")
    limit = cfg.get("max_chats", 20)
    _wait_for_list(page, limit)
    pause()
    items = []
    for r in page.eval_on_selector_all(SEL["row"], READ_ROW)[:limit]:
        if not (found := parse(r["lines"])):
            continue
        name, preview = found
        items.append({
            "source": "Messenger", "title": name, "text": preview, "ts": r["when"], "link": r["href"],
            "uid": r["href"] + "|" + hashlib.sha1(preview.encode()).hexdigest()[:12],
        })
    return items


if __name__ == "__main__":
    assert parse(["Active now", "Group chat: Home 🏠", "Home", UNREAD, "Rafi: hi", "there", "·", "45m"]) == ("Home 🏠", "Rafi: hi there")
    assert parse(["Rafi", UNREAD, "ok", "·", "1h"]) == ("Rafi", "ok")
    assert parse(["Rafi", "You: ok", "·", "1h"]) is None
    print("parse ok")
