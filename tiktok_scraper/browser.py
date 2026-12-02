"""Starts Google Chrome as a normal process and attaches Playwright over CDP."""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import socket
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from playwright.async_api import BrowserContext, Playwright

log = logging.getLogger("tiktok")


CHROME_PATHS = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
]


def find_chrome() -> str | None:
    for c in CHROME_PATHS:
        path = c if Path(c).exists() else shutil.which(c)
        if path:
            return path
    return None


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def chrome_command(chrome: str, port: int, profile: Path, headless: bool) -> list[str]:
    args = [
        chrome, f"--remote-debugging-port={port}", f"--user-data-dir={profile.resolve()}",
        "--no-first-run", "--no-default-browser-check", "--mute-audio",
        "--lang=en-US", "--accept-lang=en-US,en",
        "--window-size=1366,900", "about:blank",
    ]
    if headless:
        # Headless Chrome announces itself as "HeadlessChrome" in the UA;
        # present the same UA a normal window of this Chrome would send.
        version = subprocess.run([chrome, "--version"], capture_output=True, text=True).stdout
        major = (re.findall(r"(\d+)\.\d+\.\d+\.\d+", version) or ["131"])[0]
        platform = {
            "darwin": "Macintosh; Intel Mac OS X 10_15_7",
            "win32": "Windows NT 10.0; Win64; x64",
        }.get(sys.platform, "X11; Linux x86_64")
        ua = (f"Mozilla/5.0 ({platform}) AppleWebKit/537.36 (KHTML, like Gecko) "
              f"Chrome/{major}.0.0.0 Safari/537.36")
        args[1:1] = ["--headless=new", f"--user-agent={ua}"]
    return args


def start_chrome(chrome: str, port: int, profile: Path, headless: bool) -> subprocess.Popen:
    cmd = chrome_command(chrome, port, profile, headless)
    return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def stop_chrome(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


@asynccontextmanager
async def open_browser(p: Playwright, headless: bool, profile: Path) -> AsyncIterator[BrowserContext]:
    """Start the locally installed Google Chrome as a normal process and attach over CDP.

    A Chrome started by Playwright carries automation flags; TikTok then fails to
    render its captcha and the search page just says "Something went wrong".
    A regular Chrome process (own profile, no automation switches) behaves like a
    real user's browser. Playwright is only attached to it to drive pages and
    intercept network responses. Falls back to Playwright's Chromium if Chrome
    is not installed.
    """
    chrome = find_chrome()
    if not chrome:
        log.warning("Google Chrome not found, using Playwright Chromium (search may be blocked)")
        ctx = await p.chromium.launch_persistent_context(
            str(profile), headless=headless, viewport={"width": 1366, "height": 860},
            args=["--disable-blink-features=AutomationControlled", "--mute-audio"],
        )
        try:
            yield ctx
        finally:
            await ctx.close()
        return

    port = free_port()
    proc = await asyncio.to_thread(start_chrome, chrome, port, profile, headless)
    try:
        browser = None
        for _ in range(40):  # wait for the DevTools endpoint
            try:
                browser = await p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
                break
            except Exception:
                await asyncio.sleep(0.5)
        if browser is None:
            raise RuntimeError("Could not connect to Chrome over CDP")
        yield browser.contexts[0]
        await browser.close()
    finally:
        await asyncio.to_thread(stop_chrome, proc)
