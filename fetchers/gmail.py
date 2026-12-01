"""Gmail via the official API, gmail.readonly scope. Metadata reads never mark mail as read."""
import html
import time
from datetime import datetime, timezone

import gauth

QUERY = "-category:promotions -category:social -category:forums -in:chats"


def fetch(cfg, lookback_hours):
    svc = gauth.service("gmail", "v1", cfg.get("account", "main"))
    after = int(time.time() - lookback_hours * 3600)
    msgs = svc.users().messages().list(userId="me", q=f"after:{after} {QUERY}", maxResults=50).execute().get("messages", [])
    items = []
    for m in msgs:
        d = svc.users().messages().get(userId="me", id=m["id"], format="metadata",
                                       metadataHeaders=["From", "Subject", "List-Unsubscribe"]).execute()
        h = {x["name"]: x["value"] for x in d["payload"]["headers"]}
        if "List-Unsubscribe" in h:  # newsletters and bulk mail
            continue
        items.append({
            "source": "Gmail", "uid": m["id"],
            "title": f"{h.get('From', '?')} — {h.get('Subject', '(no subject)')}",
            "text": html.unescape(d.get("snippet", "")),
            "ts": datetime.fromtimestamp(int(d["internalDate"]) / 1000, timezone.utc).isoformat(),
            "link": f"https://mail.google.com/mail/u/0/#all/{m['id']}",
        })
    return items
