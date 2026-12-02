"""TikTok search scraper (test task).

Opens tiktok.com, searches a keyword, switches to the "Videos" tab and collects
the first N videos plus their first comments.

All data comes from intercepted TikTok API responses (Playwright network
interception). HTML/DOM is used only for navigation: typing the query,
clicking the "Videos" tab and opening video pages.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import random
import re
import shutil
import socket
import subprocess
import sys
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator
from urllib.parse import quote

from playwright.async_api import BrowserContext, Page, Playwright, Response, async_playwright

BASE_URL = "https://www.tiktok.com"

# API endpoints we care about (path fragments).
# /api/search/item/full/ is what the "Videos" tab calls; /api/search/general/full/
# belongs to the "Top" tab and is only kept in the raw dump.
SEARCH_API = ("/api/search/item/full/",)
TOP_SEARCH_API = "/api/search/general/full/"
COMMENT_API = "/api/comment/list/"

log = logging.getLogger("tiktok")


# --------------------------------------------------------------------------- #
# Capture of API responses
# --------------------------------------------------------------------------- #
@dataclass
class ApiCapture:
    """Collects JSON bodies of TikTok API responses seen by the page."""

    search_items: list[dict] = field(default_factory=list)
    comments: dict[str, list[dict]] = field(default_factory=dict)  # aweme_id -> comments
    comment_meta: dict[str, dict] = field(default_factory=dict)  # aweme_id -> {total, has_more}
    raw: list[dict] = field(default_factory=list)  # for debugging / audit
    verify_required: int = 0  # API answers that were empty because of a captcha
    keep_raw: bool = True

    async def on_response(self, response: Response) -> None:
        url = response.url
        is_search = any(p in url for p in SEARCH_API)
        is_comment = COMMENT_API in url
        is_top = TOP_SEARCH_API in url
        if not (is_search or is_comment or is_top):
            return
        # When TikTok wants a captcha, the API answers 200 with an EMPTY body and
        # a `bdturing-verify` header; the page then shows the slider captcha.
        if response.headers.get("bdturing-verify"):
            self.verify_required += 1
            log.warning("API %s asked for verification (captcha)", url.split("?")[0])
            return
        try:
            data = await response.json()
        except Exception as exc:  # body not JSON / already disposed
            log.debug("skip non-json %s: %s", url[:120], exc)
            return
        if self.keep_raw:
            self.raw.append({"url": url, "status": response.status, "body": data})

        if is_search:
            self._add_search(data)
        elif is_top:
            log.info("Top-tab search API seen (not used for results)")
        elif is_comment:
            self._add_comments(url, data)

    def _add_search(self, data: dict) -> None:
        # /search/item/full -> item_list ; /search/general/full -> data[].item
        items = data.get("item_list") or []
        for entry in data.get("data") or []:
            if isinstance(entry, dict) and entry.get("item"):
                items.append(entry["item"])
        seen = {i.get("id") for i in self.search_items}
        for item in items:
            if item.get("id") and item["id"] not in seen:
                self.search_items.append(item)
                seen.add(item["id"])
        log.info("search API: +%d items (total %d)", len(items), len(self.search_items))

    def _add_comments(self, url: str, data: dict) -> None:
        m = re.search(r"aweme_id=(\d+)", url)
        aweme_id = m.group(1) if m else None
        comments = data.get("comments") or []
        if not aweme_id and comments:
            aweme_id = str(comments[0].get("aweme_id") or "")
        if not aweme_id:
            return
        bucket = self.comments.setdefault(aweme_id, [])
        seen = {c.get("cid") for c in bucket}
        for c in comments:
            if c.get("cid") not in seen:
                bucket.append(c)
                seen.add(c.get("cid"))
        self.comment_meta[aweme_id] = {
            "total": data.get("total"),
            "has_more": bool(data.get("has_more")),
        }
        log.info("comment API: video %s +%d comments", aweme_id, len(comments))


# --------------------------------------------------------------------------- #
# Normalisation of API objects
# --------------------------------------------------------------------------- #
def _ts(value: Any) -> str | None:
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None


def _first_url(obj: Any) -> str | None:
    """TikTok image/video fields are either a string or {url_list: [...]}."""
    if isinstance(obj, str):
        return obj or None
    if isinstance(obj, dict):
        urls = obj.get("url_list") or obj.get("UrlList") or []
        return urls[0] if urls else None
    return None


def normalize_video(item: dict) -> dict:
    author = item.get("author") or {}
    stats = item.get("stats") or {}
    stats_v2 = item.get("statsV2") or {}
    video = item.get("video") or {}
    music = item.get("music") or {}
    unique_id = author.get("uniqueId") or ""
    video_id = str(item.get("id"))

    def stat(key: str) -> int | None:
        # statsV2 holds string values that do not overflow for big numbers
        if key in stats_v2:
            try:
                return int(stats_v2[key])
            except (TypeError, ValueError):
                pass
        return stats.get(key)

    return {
        "video_id": video_id,
        "url": f"{BASE_URL}/@{unique_id}/video/{video_id}" if unique_id else None,
        "description": item.get("desc"),
        "created_at": _ts(item.get("createTime")),
        "create_time_unix": item.get("createTime"),
        "author": {
            "id": author.get("id"),
            "username": unique_id,
            "nickname": author.get("nickname"),
            "verified": author.get("verified"),
            "avatar": author.get("avatarLarger") or author.get("avatarThumb"),
            "signature": author.get("signature"),
            "sec_uid": author.get("secUid"),
        },
        "author_stats": item.get("authorStats"),
        "stats": {
            "plays": stat("playCount"),
            "likes": stat("diggCount"),
            "comments": stat("commentCount"),
            "shares": stat("shareCount"),
            "saves": stat("collectCount"),
            "reposts": stat("repostCount"),
        },
        "media": {
            "cover": _first_url(video.get("cover")),
            "origin_cover": _first_url(video.get("originCover")),
            "dynamic_cover": _first_url(video.get("dynamicCover")),
            "play_url": _first_url(video.get("playAddr")),
            "download_url": _first_url(video.get("downloadAddr")),
            "duration_sec": video.get("duration"),
            "width": video.get("width"),
            "height": video.get("height"),
            "ratio": video.get("ratio"),
            "image_post": [
                _first_url(img.get("imageURL"))
                for img in ((item.get("imagePost") or {}).get("images") or [])
            ]
            or None,
        },
        "music": {
            "id": music.get("id"),
            "title": music.get("title"),
            "author": music.get("authorName"),
            "original": music.get("original"),
            "play_url": _first_url(music.get("playUrl")),
        },
        "hashtags": [
            c.get("hashtagName") for c in (item.get("textExtra") or []) if c.get("hashtagName")
        ],
        "challenges": [c.get("title") for c in (item.get("challenges") or [])],
        "location": item.get("locationCreated"),
        "is_ad": item.get("isAd"),
        "duet_enabled": item.get("duetEnabled"),
        "stitch_enabled": item.get("stitchEnabled"),
    }


def normalize_comment(c: dict) -> dict:
    user = c.get("user") or {}
    return {
        "comment_id": c.get("cid"),
        "text": c.get("text"),
        "created_at": _ts(c.get("create_time")),
        "create_time_unix": c.get("create_time"),
        "likes": c.get("digg_count"),
        "reply_count": c.get("reply_comment_total"),
        "is_author_liked": c.get("is_author_digged"),
        "language": c.get("comment_language"),
        "author": {
            "id": user.get("uid"),
            "username": user.get("unique_id"),
            "nickname": user.get("nickname"),
            "avatar": _first_url(user.get("avatar_thumb")),
        },
    }


# --------------------------------------------------------------------------- #
# Navigation helpers (DOM is used only to move around the site)
# --------------------------------------------------------------------------- #
async def human_pause(a: float = 0.8, b: float = 2.0) -> None:
    await asyncio.sleep(random.uniform(a, b))


HEADLESS = False  # set in run(); a captcha cannot be solved without a window
CAPTCHA_SELECTOR = (
    "#captcha-verify-container-main-page, .captcha-verify-container, "
    "#captcha_container, #captcha_slide_button"
)


async def wait_for_captcha(page: Page, timeout_s: int = 300) -> None:
    """If a captcha is shown, wait until a human solves it in the open browser."""
    selector = CAPTCHA_SELECTOR
    if not await page.locator(selector).count():
        return
    if HEADLESS:
        raise RuntimeError(
            "TikTok shows a captcha. Re-run with --headed and solve it once; "
            "cookies are kept in the browser profile, so later runs usually pass."
        )
    await page.bring_to_front()
    log.warning("Captcha detected - solve it in the browser window, the script will continue.")
    for _ in range(timeout_s):
        await asyncio.sleep(1)
        if not await page.locator(selector).count():
            log.info("Captcha solved, continuing.")
            await human_pause()
            return
    raise TimeoutError("Captcha was not solved in time")


SKIP_TEXTS = ("Skip", "Пропустити", "Пропустить")
COOKIE_TEXTS = ("Decline optional cookies", "Allow all", "Accept all", "Not now", "Got it")


async def unblock(page: Page) -> None:
    """Close the "Log in to TikTok" modal and drop the `inert` it leaves on #app.

    TikTok shows a login modal to guests and marks the rest of the page `inert`,
    which makes every Playwright click fail. Only navigation is affected; the
    collected data still comes from the API.
    """
    # "Log in to see more search results" wall: it has an X button.
    close = page.locator("[data-e2e='modal-close-inner-button']:visible")
    if await close.count():
        try:
            await close.first.click(timeout=3000)
            await human_pause(0.6, 1.0)
        except Exception:
            pass
    await page.evaluate(
        """(skip) => {
            const modal = document.querySelector('[class*="DivModalContent"]');
            if (modal && modal.getBoundingClientRect().width > 0) {
                const el = [...modal.querySelectorAll('*')].find(
                    e => skip.includes((e.innerText || '').trim()) && e.getBoundingClientRect().width > 0);
                const close = modal.querySelector('[data-e2e="modal-close-inner-button"]');
                (el || close)?.click();
            }
            document.querySelectorAll('[inert]').forEach(e => e.removeAttribute('inert'));
        }""",
        list(SKIP_TEXTS),
    )


BIRTHDAY = {"Month": "May", "Day": "15", "Year": "1990"}  # guest age gate, an adult date


async def fill_birthday(page: Page) -> bool:
    """Answer the "When's your birthday?" age gate that guests get after "Skip"."""
    modal = page.locator("#loginContainer")
    if not await modal.get_by_text("When's your birthday?").count():
        return False
    log.info("Age gate shown, entering an adult birthday")
    for field_name, value in BIRTHDAY.items():
        await modal.locator("[class*='DivSelectLabel']", has_text=field_name).first.click()
        await human_pause(0.3, 0.7)
        option = page.locator(f"#{field_name}-options-list-container").get_by_role(
            "option", name=value, exact=True
        )
        await option.scroll_into_view_if_needed()
        await option.click()
        await human_pause(0.3, 0.7)
    await modal.locator("[data-e2e='next-button']").click()
    await human_pause(1.5, 2.5)
    return True


async def close_interests_modal(page: Page) -> bool:
    """Close the "What would you like to watch on TikTok?" picker with its X."""
    close = page.locator("[data-floating-ui-portal] [class*='DivCloseButtonWrapper']")
    if not await close.count():
        return False
    try:
        await close.first.click(timeout=3000)
        await human_pause(0.6, 1.0)
        return True
    except Exception:
        return False


async def dismiss_popups(page: Page) -> None:
    """Close the cookie banner and the login modal (it can appear a few seconds late)."""
    for text in COOKIE_TEXTS:
        loc = page.get_by_role("button", name=text, exact=True)
        if await loc.count():
            try:
                await loc.first.click(timeout=2000)
                await human_pause(0.4, 0.9)
            except Exception:
                pass
    for _ in range(4):
        await unblock(page)
        await human_pause(0.6, 1.0)
        try:
            await fill_birthday(page)
        except Exception as exc:
            log.warning("age gate not filled: %s", exc)
        await close_interests_modal(page)
    await unblock(page)


async def type_into_search(page: Page, keyword: str) -> None:
    """Open the collapsed search box in the sidebar, type the keyword, press Enter."""
    box = page.locator("input[type='search']:visible, input[data-e2e='search-user-input']:visible")
    if not await box.count():
        await page.locator("[data-e2e='nav-search']:visible").first.click(timeout=8000)
        await human_pause(0.8, 1.5)
    await box.first.wait_for(state="visible", timeout=8000)
    await box.first.click()
    await box.first.fill("")
    await box.first.type(keyword, delay=random.randint(60, 140))
    await human_pause(0.4, 1.0)
    await box.first.press("Enter")


async def search_keyword(page: Page, keyword: str) -> None:
    await page.goto(BASE_URL, wait_until="domcontentloaded")
    await wait_for_captcha(page)
    # On the first visit the page hydrates (and sometimes reloads) for a while.
    try:
        await page.locator("[data-e2e='nav-search']").first.wait_for(state="visible", timeout=30000)
    except Exception:
        log.warning("Search button did not appear on the home page")
    await human_pause(2, 3)

    for attempt in range(3):
        await dismiss_popups(page)
        try:
            await type_into_search(page, keyword)
            break
        except Exception as exc:
            log.warning("Search box not usable (try %d): %s", attempt + 1, type(exc).__name__)
            await page.keyboard.press("Escape")
            await human_pause(1.5, 2.5)
    else:  # UI changed: fall back to the search URL TikTok itself uses
        log.warning("Opening the search URL directly")
        await page.goto(f"{BASE_URL}/search?q={quote(keyword)}", wait_until="domcontentloaded")
    await page.wait_for_load_state("domcontentloaded")
    await human_pause(2, 3.5)
    await wait_for_captcha(page)


VIDEO_TAB_RE = re.compile(r"^\s*(Videos|Video|Відео|Видео)\s*$", re.I)


async def open_videos_tab(page: Page, keyword: str, cap: ApiCapture) -> None:
    """Switch the search page to the "Videos" tab (tabs are plain divs in #search-tabs)."""
    await dismiss_popups(page)
    cap.search_items.clear()  # keep only what the Videos tab itself loads
    tab = page.locator("#search-tabs").get_by_text(VIDEO_TAB_RE).first
    try:
        await tab.click(timeout=15000)
    except Exception as exc:
        log.warning("Videos tab not clickable (%s); opening it by URL", type(exc).__name__)
        await page.goto(f"{BASE_URL}/search/video?q={quote(keyword)}", wait_until="domcontentloaded")
    await human_pause(2.5, 4)
    await wait_for_captcha(page)


async def collect_search_results(page: Page, cap: ApiCapture, limit: int) -> list[dict]:
    """Scroll the Videos tab until the search API returned `limit` items."""
    for attempt in range(10):
        await wait_for_captcha(page)
        if len(cap.search_items) >= limit:
            break
        if not cap.search_items and cap.verify_required and attempt in (2, 5):
            # Captcha solved but the page kept the empty answer: reload the tab.
            log.info("Reloading the Videos tab to repeat the search request")
            await page.reload(wait_until="domcontentloaded")
            await human_pause(3, 5)
            continue
        await page.mouse.wheel(0, random.randint(1200, 2000))
        await human_pause(1.5, 2.5)
    return cap.search_items[:limit]


async def collect_comments(
    context: BrowserContext, cap: ApiCapture, video: dict, min_comments: int
) -> None:
    """Open the video page; the page itself calls /api/comment/list/ which we intercept."""
    if not video.get("url"):
        return
    page = await context.new_page()
    try:
        await page.goto(video["url"], wait_until="domcontentloaded")
        await human_pause(3, 5)
        await wait_for_captcha(page)
        vid = video["video_id"]
        # The right panel opens on "You may like"; comments load when the
        # "Comments" tab (or the comment icon) is clicked. Guest pop-ups (login,
        # age gate, interests) can show up late, so retry a few times.
        for attempt in range(3):
            if vid in cap.comments:
                break
            await dismiss_popups(page)
            await wait_for_captcha(page)
            btn = page.get_by_text(re.compile(r"^\s*Comments\s*$")).first
            if not await btn.count():
                btn = page.locator("[data-e2e='comment-icon'], [data-e2e='browse-comment']").first
            try:
                await btn.click(timeout=8000)
            except Exception as exc:
                log.warning("comment tab not clickable (try %d): %s", attempt + 1, type(exc).__name__)
            await human_pause(2, 3)
        # Scroll the comment list a bit to trigger the next page if needed.
        for _ in range(3):
            have = len(cap.comments.get(vid, []))
            if have >= min_comments or not cap.comment_meta.get(vid, {}).get("has_more", True):
                break
            # Scroll inside the comment panel to make the page request the next page.
            await page.evaluate(
                """() => { const l = document.querySelector('[class*="DivCommentListContainer"], [class*="CommentList"]');
                           if (l) { const s = l.closest('[class*="Scroll"], [class*="Container"]') || l; s.scrollBy(0, 3000); l.scrollIntoView(false); } }"""
            )
            await page.mouse.wheel(0, 1500)
            await human_pause(1.5, 2.5)
    finally:
        await page.close()


# --------------------------------------------------------------------------- #
# Browser
# --------------------------------------------------------------------------- #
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
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
async def run(keyword: str, limit: int, min_comments: int, out: Path, headless: bool) -> dict:
    global HEADLESS
    HEADLESS = headless
    cap = ApiCapture()
    profile = Path(__file__).with_name(".browser-profile-chrome")
    async with async_playwright() as p, open_browser(p, headless, profile) as context:
        context.on("response", lambda r: asyncio.ensure_future(cap.on_response(r)))
        page = context.pages[0] if context.pages else await context.new_page()

        log.info("Searching TikTok for %r", keyword)
        await search_keyword(page, keyword)
        await open_videos_tab(page, keyword, cap)
        items = await collect_search_results(page, cap, limit)
        if not items:
            raise RuntimeError("Search API returned no videos (captcha or layout change?)")

        videos = [normalize_video(i) for i in items]
        for v in videos:
            log.info("Collecting comments for %s", v["url"])
            await collect_comments(context, cap, v, min_comments)
            await human_pause(1.5, 3)
        await asyncio.sleep(1)  # let pending response handlers finish

    result = {
        "keyword": keyword,
        "collected_at": datetime.now(tz=timezone.utc).isoformat(),
        "source": "TikTok web API responses intercepted with Playwright",
        "videos": [
            {
                **v,
                "comments_meta": cap.comment_meta.get(v["video_id"], {}),
                "comments": [normalize_comment(c) for c in cap.comments.get(v["video_id"], [])],
            }
            for v in videos
        ],
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    raw_path = out.with_name(out.stem + "_raw_api.json")
    raw_path.write_text(json.dumps(cap.raw, ensure_ascii=False, indent=1), encoding="utf-8")
    log.info("Saved %d videos -> %s (raw API dump: %s)", len(videos), out, raw_path)
    return result


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("keyword", nargs="?", default="python programming")
    ap.add_argument("--limit", type=int, default=5, help="number of videos (default 5)")
    ap.add_argument("--min-comments", type=int, default=20, help="comments to aim for per video")
    ap.add_argument("--out", type=Path, default=Path("output/result.json"))
    ap.add_argument(
        "--headed", action="store_true",
        help="show the browser window (use it if a captcha has to be solved by hand)",
    )
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(run(args.keyword, args.limit, args.min_comments, args.out, not args.headed))


if __name__ == "__main__":
    main()
