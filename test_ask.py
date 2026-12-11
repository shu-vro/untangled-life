"""Q&A retrieval check: `uv run test_ask.py`. Uses the real briefing.db; no LLM call."""
from datetime import date
from unittest import mock

import bot

with mock.patch("summarise.answer", lambda cfg, q, recent, older: (recent, older)):
    recent, older = bot.ask({}, "do I have any exam tomorrow?")
print(len(recent), "recent,", len(older), "older")
assert [r["rowid"] for r in recent] == sorted(r["rowid"] for r in recent), "recent must be append-only order"
assert not {r["rowid"] for r in recent} & {r["rowid"] for r in older}
if date.today() <= date(2026, 12, 16):  # the case that failed: Sat DSP CT + SWE Lab 6 must reach the LLM
    assert any("Sat- DSP CT" in r["text"] for r in recent)
    assert any("SWE Lab 6" in r["text"] for r in recent)
print("ok")
