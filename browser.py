"""Attach Playwright to a dedicated Brave profile over CDP. Read-only helpers only."""
import os
import random
import subprocess
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = Path(__file__).parent


class LoginRequired(Exception):
    """Raised with the platform name when its web session has expired."""


def pause(lo=2.0, hi=5.0):
    time.sleep(random.uniform(lo, hi))


def _up(port):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2)
        return True
    except OSError:
        return False


def ensure_brave(cfg):
    port = cfg["port"]
    if _up(port):
        return
    profile = (BASE / os.path.expanduser(cfg["profile_dir"])).resolve()
    subprocess.Popen([cfg["path"], f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
                      "--no-first-run", "--no-default-browser-check"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(40):
        time.sleep(1)
        if _up(port):
            time.sleep(3)  # let the restored session settle
            return
    raise RuntimeError(f"Brave did not open debug port {port}")


class Browser:
    """`with Browser(cfg) as br: page = br.page(url)` — reuses an open tab for that site if there is one."""

    def __init__(self, cfg):
        self.cfg = cfg

    def __enter__(self):
        ensure_brave(self.cfg)
        self.pw = sync_playwright().start()
        self.browser = self.pw.chromium.connect_over_cdp(f"http://127.0.0.1:{self.cfg['port']}")
        self.ctx = self.browser.contexts[0]
        return self

    def page(self, url):
        host = url.split("/")[2]
        for p in self.ctx.pages:
            if host in p.url:
                return p  # keep the tab open between runs: no reloads, gentler on the site
        p = self.ctx.new_page()
        p.goto(url, wait_until="domcontentloaded", timeout=60000)
        return p

    def __exit__(self, *exc):
        self.pw.stop()  # disconnects only; Brave and its tabs stay open
