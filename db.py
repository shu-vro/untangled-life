"""SQLite store: seen items (with full-text search), key/value state, and the website list."""
import hashlib
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

PATH = Path(__file__).with_name("briefing.db")

SCHEMA = """
create table if not exists items(
  source text, uid text, title text, text text, ts text, link text, due text, meta text,
  hash text, seen_at real,
  briefed int default 0, pinged int default 0, reminded int default 0, calendared int default 0,
  primary key(source, uid));
create virtual table if not exists fts using fts5(title, text, content=items);
create trigger if not exists items_ai after insert on items begin
  insert into fts(rowid, title, text) values (new.rowid, new.title, new.text); end;
create trigger if not exists items_au after update of title, text on items begin
  insert into fts(fts, rowid, title, text) values ('delete', old.rowid, old.title, old.text);
  insert into fts(rowid, title, text) values (new.rowid, new.title, new.text); end;
create table if not exists kv(k text primary key, v text);
create table if not exists sites(url text primary key, watch int default 0, selector text);
"""
FLAGS = {"briefed", "pinged", "reminded", "calendared"}


@contextmanager
def db():
    c = sqlite3.connect(PATH, timeout=30)
    c.row_factory = sqlite3.Row
    try:
        with c:
            yield c
    finally:
        c.close()


with db() as _c:
    _c.executescript(SCHEMA)


def save(items, done=()):
    """Insert new items; re-flag changed ones as unreported. Returns number new or changed.
    `done` flags (e.g. "briefed") are set on these items: for history that is searchable but not news."""
    n = 0
    with db() as c:
        for it in items:
            h = hashlib.sha1(json.dumps([it.get("title"), it.get("text"), it.get("due")]).encode()).hexdigest()
            key = (it["source"], it["uid"])
            row = c.execute("select hash from items where source=? and uid=?", key).fetchone()
            if row and row["hash"] == h:
                continue
            vals = (it.get("title", ""), it.get("text", ""), it.get("ts", ""), it.get("link"), it.get("due"),
                    json.dumps(it.get("meta", {})), h)
            if row:
                c.execute("update items set title=?, text=?, ts=?, link=?, due=?, meta=?, hash=?,"
                          " briefed=0, pinged=0, reminded=0, calendared=0 where source=? and uid=?", vals + key)
            else:
                c.execute("insert into items(title, text, ts, link, due, meta, hash, source, uid, seen_at)"
                          " values (?,?,?,?,?,?,?,?,?,?)", vals + key + (time.time(),))
            for f in done:
                assert f in FLAGS
                c.execute(f"update items set {f}=1 where source=? and uid=?", key)
            n += 1
    return n


def rows(sql, *args):
    with db() as c:
        return [dict(r) | {"meta": json.loads(r["meta"] or "{}")} if "meta" in r.keys() else dict(r)
                for r in c.execute(sql, args)]


def pending(flag, extra="1=1", *args):
    assert flag in FLAGS
    return rows(f"select rowid, * from items where {flag}=0 and {extra} order by seen_at", *args)


def mark(items, flag):
    assert flag in FLAGS
    with db() as c:
        c.executemany(f"update items set {flag}=1 where rowid=?", [(i["rowid"],) for i in items])


def search(query, limit=40):
    try:
        return rows("select items.rowid, items.* from fts join items on items.rowid = fts.rowid"
                    " where fts match ? order by rank limit ?", query, limit)
    except sqlite3.OperationalError:  # bad FTS syntax from odd input
        return []


def get(k, default=None):
    with db() as c:
        r = c.execute("select v from kv where k=?", (k,)).fetchone()
    return json.loads(r["v"]) if r else default


def put(k, v):
    with db() as c:
        c.execute("insert or replace into kv values (?, ?)", (k, json.dumps(v)))


def sites():
    return rows("select * from sites order by url")


def add_site(url, watch=False, selector=None):
    with db() as c:
        c.execute("insert or replace into sites values (?, ?, ?)", (url, int(watch), selector))


def remove_site(url):
    with db() as c:
        return c.execute("delete from sites where url=?", (url,)).rowcount


if __name__ == "__main__":  # self-check on a throwaway DB
    import tempfile
    PATH = Path(tempfile.mkdtemp()) / "t.db"
    with db() as _c:
        _c.executescript(SCHEMA)
    it = {"source": "X", "uid": "1", "title": "Exam notice", "text": "exam on monday"}
    assert save([it]) == 1 and save([it]) == 0
    assert save([it | {"text": "exam moved to tuesday"}]) == 1
    assert [r["text"] for r in search('"tuesday"')] == ["exam moved to tuesday"]
    p = pending("briefed"); mark(p, "briefed"); assert pending("briefed") == []
    put("a", {"b": 1}); assert get("a") == {"b": 1}
    print("db ok")
