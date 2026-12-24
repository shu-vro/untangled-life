"""Facebook: names of friends whose birthday is today, from the birthdays page. Read-only: never clicks or writes a wish."""
import re
import time
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

from browser import LoginRequired, pause

URL = "https://www.facebook.com/events/birthdays/"  # without the last slash Facebook opens a "Page Isn't Available" page
SEL = {  # fix here when Facebook changes its layout
    "row": ", ".join(f"[role=main] {s}" for s in ("h1", "h2", "h3", "h4", "[role=heading]", "a[href]")),
    "logged_out": "input[name='email'], input[name='pass']",
}
# The headings that split the page: today's, recent and upcoming birthdays, then one per month
SECTION = re.compile(r"(today|recent|upcoming|later)\b|(january|february|march|april|may|june|july|august|september"
                     r"|october|november|december)$", re.I)
READ_ROWS = "els => els.map(e => [e.tagName === 'A' ? e.href : '', e.innerText.trim().split('\\n')[0]])"


def profile(href):
    """Stable profile address without tracking parameters, or None if the link is not a profile."""
    u = urlsplit(href)
    path = u.path.strip("/")
    if path == "profile.php":
        return f"https://www.facebook.com/profile.php?id={parse_qs(u.query).get('id', [''])[0]}"
    # profiles are /username or /people/Name/id; anything deeper is a story, a post or a chat
    if u.hostname != "www.facebook.com" or not path or ("/" in path and not path.startswith("people/")):
        return None
    return f"https://www.facebook.com/{path}"


def parse(rows):
    """{profile link: name} under the "Today" heading, or None if the page has no birthday sections at all.
    rows: [href, first line of text] in page order; href is "" for headings."""
    people, today, seen = {}, False, False
    for href, text in rows:
        if not href:
            if SECTION.match(text):
                seen, today = True, text.lower().startswith("today")
        elif today and text and (link := profile(href)):
            people.setdefault(link, text)
    return people if seen else None


def fetch(br):
    page = br.page(URL)
    people, end = None, time.time() + 45
    while people is None and time.time() < end:
        pause()  # sections render a few seconds after the page loads
        if page.query_selector(SEL["logged_out"]) or "login" in page.url:
            raise LoginRequired("Facebook")
        if parse(page.eval_on_selector_all(SEL["row"], READ_ROWS)) is not None:
            pause()  # let the rest of the list arrive, then read it once more
            people = parse(page.eval_on_selector_all(SEL["row"], READ_ROWS))
    if people is None:
        raise RuntimeError("Facebook birthdays did not load (page layout changed?)")
    day = datetime.now()
    return [{"source": "Facebook", "title": name, "text": f"Birthday today, {day:%A %d %B}", "ts": f"{day:%Y-%m-%d}",
             "link": link, "uid": f"{link}|{day:%Y-%m-%d}"} for link, name in people.items()]


if __name__ == "__main__":
    fb = "https://www.facebook.com/"
    assert parse([["", "Birthdays"], ["", "Today's birthdays"], [fb + "rafi?__tn__=x", ""], [fb + "rafi?__tn__=y", "Rafi"],
                  [fb + "messages/t/1", "Message"],
                  ["https://m.facebook.com/story/graphql_permalink/?graphql_id=x", "View post"], [fb + "profile.php?id=7&x=1", "April Khan"],
                  ["", "Upcoming birthdays"], [fb + "mitu", "Mitu"]]) == {fb + "rafi": "Rafi", fb + "profile.php?id=7": "April Khan"}
    assert parse([["", "Upcoming birthdays"], [fb + "mitu", "Mitu"]]) == {}  # nobody today
    assert parse([["", "Something else"], [fb + "mitu", "Mitu"]]) is None  # layout changed
    print("birthdays ok")
