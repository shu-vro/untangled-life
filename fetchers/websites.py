"""Website change detection. Plain HTTP GET + text extraction; compares with the last saved snapshot."""
import difflib
import hashlib
import re
from datetime import datetime, timezone

import requests
from bs4 import BeautifulSoup

import db

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"}


def text_of(url, selector=None):
    r = requests.get(url, headers=UA, timeout=30)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    for t in soup(["script", "style", "noscript", "nav", "footer", "header", "svg"]):
        t.decompose()
    node = (soup.select_one(selector) if selector else None) or soup.find("main") or soup.find("article") or soup.body or soup
    return "\n".join(re.sub(r"\s+", " ", s) for s in node.get_text("\n", strip=True).splitlines() if s.strip())


def check(site):
    """Returns (old, new) when the page text changed since last check, else None. First visit only saves."""
    key = "site:" + site["url"]
    new, old = text_of(site["url"], site.get("selector")), db.get(key)
    db.put(key, new)
    return (old, new) if old is not None and old != new else None


def as_item(site, old, new):
    diff = [l for l in difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=0)
            if l[:1] in "+-" and not l.startswith(("+++", "---"))]
    return {"source": "Websites", "title": site["url"], "link": site["url"],
            "uid": site["url"] + "|" + hashlib.sha1(new.encode()).hexdigest()[:12],
            "text": "\n".join(diff)[:2000], "ts": datetime.now(timezone.utc).isoformat(),
            "meta": {"old": old[-1500:], "new": new[-1500:]}}


def fetch(watch=None):
    """(changed sites as items, failed urls). watch=None → all, True/False → only watched / unwatched."""
    items, failed = [], []
    for s in db.sites():
        if watch is None or bool(s["watch"]) == watch:
            try:
                if ch := check(s):
                    items.append(as_item(s, *ch))
            except Exception as e:
                failed.append(f"{s['url']} ({type(e).__name__})")
    return items, failed
