"""Playwright's own Chromium with a dedicated, persistent profile. Read-only helpers only."""
import os
import random
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = Path(__file__).parent


class LoginRequired(Exception):
    """Raised with the platform name when its web session has expired."""


def pause(lo=2.0, hi=5.0):
    time.sleep(random.uniform(lo, hi))


class Browser:
    """`with Browser(cfg) as br: page = br.page(url)` — reuses this run's open tab for that site if there is one."""

    def __init__(self, cfg, headless=None):
        self.profile = (BASE / os.path.expanduser(cfg["profile_dir"])).resolve()
        self.headless = cfg.get("headless", True) if headless is None else headless

    def __enter__(self):
        self.ctx, self.pw = None, sync_playwright().start()
        try:
            self.ctx = self.pw.chromium.launch_persistent_context(
                self.profile, headless=self.headless,
                channel="chromium",  # full browser in headless too, not the cut-down headless shell
                locale="en-US",  # the fetchers match English labels and US dates
                viewport={"width": 1400, "height": 1000})
            # drop the "Headless" marker, which WhatsApp/Messenger reject
            self.ua = self.ctx.pages[0].evaluate("navigator.userAgent").replace("HeadlessChrome", "Chrome")
        except BaseException:
            self.__exit__()  # half-started: stop playwright, or every later start fails
            raise
        return self

    def page(self, url):
        host = url.split("/")[2]
        for p in self.ctx.pages:
            if host in p.url:
                return p
        p = self.ctx.new_page()
        self.ctx.new_cdp_session(p).send("Network.setUserAgentOverride", {"userAgent": self.ua})
        p.goto(url, wait_until="domcontentloaded", timeout=60000)
        return p

    def __exit__(self, *exc):
        try:
            if self.ctx:
                self.ctx.close()
        finally:
            self.pw.stop()
