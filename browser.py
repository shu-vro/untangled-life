"""Attach Playwright to a dedicated Brave profile over CDP. Read-only helpers only."""
import json
import os
import random
import shutil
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
    """Start Brave if nothing answers on the port. Returns the process we started, or None if one was already up
    (e.g. a visible Brave you opened to log in) — that one is left alone."""
    port = cfg["port"]
    if _up(port):
        return None
    profile = (BASE / os.path.expanduser(cfg["profile_dir"])).resolve()
    args = [cfg["path"], f"--remote-debugging-port={port}", f"--user-data-dir={profile}",
            "--no-first-run", "--no-default-browser-check",
            # less RAM/CPU: no sync, no background updates, no GPU process in headless
            "--disable-background-networking", "--disable-sync", "--disable-component-update",
            "--disable-features=Translate,MediaRouter,OptimizationHints", "--disable-gpu"]
    if cfg.get("headless", True):
        args += ["--headless=new", "--window-size=1400,1000"]
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    for _ in range(40):
        time.sleep(1)
        if _up(port):
            time.sleep(3)  # let the restored session settle
            return proc
    proc.kill()
    raise RuntimeError(f"Brave did not open debug port {port}")


def _ua(port):
    """Browser UA without the "Headless" marker, which WhatsApp/Messenger reject."""
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=2) as r:
        return json.load(r)["User-Agent"].replace("HeadlessChrome", "Chrome")


class Browser:
    """`with Browser(cfg) as br: page = br.page(url)` — reuses an open tab for that site if there is one."""

    def __init__(self, cfg):
        self.cfg = cfg

    def __enter__(self):
        self.proc, self.pw = ensure_brave(self.cfg), None
        try:
            self.ua = _ua(self.cfg["port"])
            self.pw = sync_playwright().start()
            self.browser = self.pw.chromium.connect_over_cdp(f"http://127.0.0.1:{self.cfg['port']}")
            self.ctx = self.browser.contexts[0]
        except BaseException:
            self.__exit__()  # half-started: stop playwright and close the Brave we launched, or every later start fails
            raise
        return self

    def page(self, url):
        host = url.split("/")[2]
        mine = [p for p in self.ctx.pages if host in p.url]
        for extra in mine[1:]:
            extra.close()  # restored sessions pile up duplicate tabs, each a ~250 MB renderer
        if mine:
            p = mine[0]  # keep the tab open between runs: no reloads, gentler on the site
            if "Headless" not in p.evaluate("navigator.userAgent"):
                return p
            # tab restored by Brave at launch never got the override: WhatsApp shows "update Chrome" instead
            self.ctx.new_cdp_session(p).send("Network.setUserAgentOverride", {"userAgent": self.ua})
            p.goto(url, wait_until="domcontentloaded", timeout=60000)
            return p
        p = self.ctx.new_page()
        self.ctx.new_cdp_session(p).send("Network.setUserAgentOverride", {"userAgent": self.ua})
        p.goto(url, wait_until="domcontentloaded", timeout=60000)
        return p

    def __exit__(self, *exc):
        if self.pw:
            self.pw.stop()
        if self.proc:  # we started it, so close it; a Brave you opened yourself stays open
            self.proc.terminate()
            try:
                self.proc.wait(15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            _clean_clones()


def _clean_clones():
    """Each Brave start clones its app bundle into a temp folder, and Brave closed this way never deletes it:
    132 piled up in a week. Delete them all, but only when no Brave at all is running, since a running one uses its clone."""
    if subprocess.run(["pgrep", "-f", "Brave Browser"], capture_output=True).returncode == 0:
        return  # some Brave still running (yours, or ours still exiting): the next run cleans up
    tmp = subprocess.run(["getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True).stdout.strip()
    if tmp:
        shutil.rmtree(Path(tmp).parent / "X" / "com.brave.Browser.code_sign_clone", ignore_errors=True)
