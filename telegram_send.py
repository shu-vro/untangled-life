"""Telegram Bot API: send to your own chat (MarkdownV2), poll for your messages.
The token never appears in logs or errors.

Messages are written in ordinary Markdown and converted by to_v2():
  **bold**  *italic* / _italic_  __underline__  ~~strike~~  ||spoiler||  `code`  [text](url)
  "> " quote lines (more than 3 lines → collapsible)   "- " bullets   # heading → bold line
Plain text gets MarkdownV2-escaped after conversion. Use esc() on scraped text you embed, so its
*, _, [ etc. stay literal.
"""
import logging
import os
import re

import requests

LIMIT = 3500  # source chars per message; escaping grows it, Telegram's cap is 4096
log = logging.getLogger("telegram")

V2_SPECIAL = re.compile(r"([_*\[\]()~`>#+\-=|{}.!\\])")
INLINE = re.compile(r"""
    \\(?P<esc>[^\w\s])                                   # \* written to mean a literal *
  | `(?P<code>[^`\n]+)`
  | \[(?P<ltext>[^\]\n]+)\]\((?P<url>[^)\s]+)\)
  | \*\*(?P<b>.+?)\*\*
  | __(?P<u>.+?)__
  | ~~(?P<s>.+?)~~
  | \|\|(?P<sp>.+?)\|\|
  | (?<![\w*])\*(?![\s*])(?P<i1>.+?)(?<![\s*])\*(?![\w*])
  | (?<!\w)_(?![\s_])(?P<i2>.+?)(?<![\s_])_(?!\w)
""", re.X)
WRAP = {"b": "*", "u": "__", "s": "~", "sp": "||", "i1": "_", "i2": "_"}


def esc(s):
    """Escape text for embedding in a Markdown message: every special char stays literal."""
    return V2_SPECIAL.sub(r"\\\1", str(s or ""))


def quote(text):
    """Scraped text as a Markdown quote block (collapses when longer than 3 lines)."""
    return "\n".join("> " + esc(l) for l in str(text or "").splitlines() or [""])


def inline(s):
    out, pos = [], 0
    for m in INLINE.finditer(s):
        out.append(esc(s[pos:m.start()]))
        pos = m.end()
        g = {k: v for k, v in m.groupdict().items() if v is not None}
        if "esc" in g:
            out.append("\\" + g["esc"])
        elif "code" in g:
            out.append("`" + re.sub(r"([`\\])", r"\\\1", g["code"]) + "`")
        elif "url" in g:
            out.append(f"[{inline(g['ltext'])}](" + re.sub(r"([)\\])", r"\\\1", g["url"]) + ")")
        else:
            (k, v), = g.items()
            out.append(WRAP[k] + inline(v) + WRAP[k])
    out.append(esc(s[pos:]))
    return "".join(out)


def _line(line):
    if m := re.match(r"#{1,6}\s+(.*)", line):
        return "*" + inline(m[1].replace("**", "")) + "*"
    if m := re.match(r"(\s*)[-*+]\s+(.*)", line):
        return m[1] + "• " + inline(m[2])
    if re.fullmatch(r"\s*([-*_])(\s*\1){2,}\s*", line):
        return "──────────"
    return inline(line)


def to_v2(md):
    out, quote, in_code = [], [], False

    def flush():
        if len(quote) > 3:  # long quotes collapse
            quote[0], quote[-1] = "**" + quote[0], quote[-1] + "||"
        out.extend(quote)
        quote.clear()

    for line in md.split("\n"):
        if line.strip().startswith("```"):
            flush()
            in_code = not in_code
            out.append("```")
        elif in_code:
            out.append(re.sub(r"([`\\])", r"\\\1", line))
        elif m := re.match(r"\s*>\s?(.*)", line):
            quote.append(">" + _line(m[1]))
        else:
            flush()
            out.append(_line(line))
    flush()
    return "\n".join(out) + ("\n```" if in_code else "")


def _call(method, http_timeout=30, **params):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{method}", json=params, timeout=http_timeout)
        r.raise_for_status()
        return r.json()["result"]
    except requests.RequestException as e:
        detail = getattr(e.response, "text", "") if getattr(e, "response", None) is not None else ""
        raise RuntimeError(f"Telegram {method} failed: {str(e).replace(token, '***')} {detail[:200]}") from None


def split(text, n=LIMIT):
    parts = []
    while len(text) > n:
        cut = text.rfind("\n\n", 0, n)  # prefer section breaks so formatting isn't cut in half
        cut = cut if cut > n // 3 else text.rfind("\n", 0, n)
        cut = cut if cut > n // 3 else n
        parts.append(text[:cut])
        text = text[cut:].lstrip("\n")
    return parts + [text] if text else parts


def send(md, chat_id):
    for part in split(md.strip()):
        try:
            _call("sendMessage", chat_id=chat_id, text=to_v2(part), parse_mode="MarkdownV2",
                  link_preview_options={"is_disabled": True})
        except RuntimeError as e:
            if "400" not in str(e):
                raise
            log.warning("MarkdownV2 rejected, sending plain: %s", e)
            _call("sendMessage", chat_id=chat_id, text=part, link_preview_options={"is_disabled": True})


def updates(offset):
    return _call("getUpdates", http_timeout=60, offset=offset, timeout=50, allowed_updates=["message"])


if __name__ == "__main__":
    s = "line\n" * 2000
    assert all(len(p) <= LIMIT for p in split(s)) and "".join(split(s)).count("line") == 2000
    assert split("x" * 8000) == ["x" * 3500, "x" * 3500, "x" * 1000]
    assert to_v2("**hi** 2.0 Rafi-067(B) [open ↗](https://x.y/a?b=1)") == \
        r"*hi* 2\.0 Rafi\-067\(B\) [open ↗](https://x.y/a?b=1)"
    assert to_v2("*it* _it_ __u__ ~~s~~ ||sp|| `a.b` 1st-30_(Section-B) snake_case") == \
        r"_it_ _it_ __u__ ~s~ ||sp|| `a.b` 1st\-30\_\(Section\-B\) snake\_case"
    assert to_v2("**a *b* c**") == "*a _b_ c*"
    assert to_v2("- **x** — y.\n# Head **H**") == r"• *x* — y\." + "\n*Head H*"
    assert to_v2("> 1\n> 2") == ">1\n>2"
    assert to_v2("> 1\n> - 2\n> 3\n> 4!") == "**>1\n>• 2\n>3\n>4\\!||"
    assert to_v2("Name: " + esc("*Notice* [x]")) == r"Name: \*Notice\* \[x\]"
    print("telegram ok")
