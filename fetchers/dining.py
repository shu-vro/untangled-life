"""RUET student portal: has tomorrow's meal token been bought? Read-only.

Signs in with RUET_EMAIL / RUET_PASSWORD from .env (Laravel form login), reads the
"Daily Meal Summary" table on /student/dining, and never touches Buy / Transfer / Recharge.
"""
import os
from datetime import date, datetime, timedelta

import requests
from bs4 import BeautifulSoup

from browser import LoginRequired

BASE = "https://students.ruet.ac.bd"
DINING = BASE + "/student/dining"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131 Safari/537.36"}


def parse(html):
    """Rows of the Daily Meal Summary table: [{date, meal, tokens, meals, total}]."""
    soup = BeautifulSoup(html, "html.parser")
    table = next((t for t in soup.find_all("table") if "meal type" in t.get_text(" ").lower()), None)
    if table is None:
        raise RuntimeError("Daily Meal Summary table not found (page layout changed?)")
    rows = []
    for tr in table.select("tbody tr"):
        cells = [td.get_text(" ", strip=True) for td in tr.find_all("td")]
        try:
            d = datetime.strptime(cells[0], "%d %b %Y").date()
        except (ValueError, IndexError):
            continue  # "no records" row etc.
        rows.append({"date": d, "meal": cells[1], "tokens": cells[2], "meals": cells[3], "total": cells[4]})
    return rows


def fetch_html():
    email, password = os.environ.get("RUET_EMAIL"), os.environ.get("RUET_PASSWORD")
    if not (email and password):
        raise LoginRequired("RUET portal (set RUET_EMAIL and RUET_PASSWORD in .env)")
    s = requests.Session()
    s.headers.update(UA)
    login = s.get(BASE + "/login", timeout=30)
    login.raise_for_status()
    token = BeautifulSoup(login.text, "html.parser").select_one("input[name=_token]")
    s.post(BASE + "/login", timeout=30,
           data={"_token": token["value"] if token else "", "email": email, "password": password}).raise_for_status()
    r = s.get(DINING, timeout=30)
    r.raise_for_status()
    if r.url.rstrip("/").endswith("/login"):
        raise LoginRequired("RUET portal (login failed: check RUET_EMAIL / RUET_PASSWORD in .env)")
    return r.text


def tomorrow(today: date):
    """The summary row for tomorrow's date, or None if no token was bought."""
    want = today + timedelta(days=1)
    return next((r for r in parse(fetch_html()) if r["date"] == want), None)


def report(today: date):
    """(bought?, Telegram Markdown message) for tomorrow's meal token."""
    from telegram_send import esc
    day, row = today + timedelta(days=1), tomorrow(today)
    if row:
        return True, (f"✅ **Meal token bought** for {day:%a %d %b}\n"
                      f"- {esc(row['meal'])} · {esc(row['tokens'])} token · {esc(row['total'])}")
    return False, (f"🍽 **No meal token for tomorrow** · __{day:%a %d %b}__\n"
                   f"Grab it before the counter closes 👉 [Dining page ↗]({DINING})")


if __name__ == "__main__":
    html = """<table><thead><tr><th>Date</th><th>Meal Type</th><th>Tokens</th><th>Meals</th><th>Total</th></tr></thead>
    <tbody><tr><td>03 Dec 2026</td><td>Lunch &amp; Dinner</td><td>1</td><td>2</td><td>Tk 80.00</td></tr>
    <tr><td colspan="5">No records</td></tr></tbody></table>"""
    rows = parse(html)
    assert rows == [{"date": date(2026, 12, 3), "meal": "Lunch & Dinner", "tokens": "1", "meals": "2", "total": "Tk 80.00"}]
    print("parse ok")
