"""Google Classroom (read-only API) + deadline events in your own Google Calendar."""
import hashlib
from datetime import datetime, timedelta, timezone

from googleapiclient.errors import HttpError

import db
import gauth


def _due(w):
    d = w.get("dueDate")
    if not d:
        return None
    t = w.get("dueTime", {})
    # ponytail: no dueTime means "end of day"; 17:59 UTC = 23:59 Dhaka. Wrong for other timezones.
    h, m = (t.get("hours", 0), t.get("minutes", 0)) if t else (17, 59)
    return datetime(d["year"], d["month"], d["day"], h, m, tzinfo=timezone.utc).isoformat()


def _t(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# num_retries: also retries socket timeouts, which flaky Wi-Fi turns into "Classroom failed" every few runs
def fetch(cfg, lookback_hours):
    svc = gauth.service("classroom", "v1", cfg.get("account", "main"))
    now = datetime.now(timezone.utc)
    since = now - timedelta(hours=lookback_hours)
    items = []
    # ponytail: first page only (50 courses, 20 posts each) — enough for a student.
    for c in svc.courses().list(courseStates=["ACTIVE"], pageSize=50).execute(num_retries=3).get("courses", []):
        cid, name = c["id"], c["name"]
        for a in svc.courses().announcements().list(courseId=cid, pageSize=20, orderBy="updateTime desc").execute(num_retries=3).get("announcements", []):
            if _t(a["updateTime"]) >= since:
                items.append({"source": "Classroom", "uid": "a" + a["id"], "title": f"{name}: announcement",
                              "text": a.get("text", ""), "ts": a["updateTime"], "link": a.get("alternateLink")})
        for w in svc.courses().courseWork().list(courseId=cid, pageSize=20, orderBy="updateTime desc").execute(num_retries=3).get("courseWork", []):
            due = _due(w)
            if _t(w["updateTime"]) >= since or (due and _t(due) > now):
                items.append({"source": "Classroom", "uid": "w" + w["id"], "title": f"{name}: {w.get('title', '')}",
                              "text": w.get("description", ""), "ts": w["updateTime"], "due": due,
                              "link": w.get("alternateLink")})
    return items


def sync_calendar(cfg):
    """Add each upcoming Classroom deadline to the primary calendar once (stable event id, so no duplicates)."""
    todo = db.pending("calendared", "source='Classroom' and due is not null")
    if not todo:
        return 0
    svc = gauth.service("calendar", "v3", cfg.get("calendar_account", "main"))
    now = datetime.now(timezone.utc)
    for r in todo:
        due = _t(r["due"])
        if due > now:
            eid = hashlib.sha1(r["uid"].encode()).hexdigest()  # hex is valid base32hex
            body = {"id": eid, "summary": f"Due: {r['title']}",
                    "description": f"{r['link'] or ''}\n\n{(r['text'] or '')[:1000]}",
                    "start": {"dateTime": (due - timedelta(minutes=30)).isoformat()},
                    "end": {"dateTime": due.isoformat()},
                    "reminders": {"useDefault": False, "overrides": [{"method": "popup", "minutes": 24 * 60}]}}
            try:
                svc.events().insert(calendarId="primary", body=body).execute(num_retries=3)
            except HttpError as e:
                if e.resp.status != 409:
                    raise
                svc.events().update(calendarId="primary", eventId=eid, body=body).execute(num_retries=3)  # due date changed
        db.mark([r], "calendared")
    return len(todo)
