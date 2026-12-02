"""Moving around tiktok.com: pop-ups, search box, "Videos" tab, comments, captcha.

The DOM is used here only to navigate. No data is read from the page: what the
page loads is captured from the network by :class:`ApiCapture`.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
from contextvars import ContextVar
from urllib.parse import quote

from playwright.async_api import BrowserContext, Page

from .capture import ApiCapture
from .config import BASE_URL

log = logging.getLogger("tiktok")


async def human_pause(a: float = 0.8, b: float = 2.0) -> None:
    await asyncio.sleep(random.uniform(a, b))


# True when the browser has no window: a captcha cannot be solved by hand then.
HEADLESS: ContextVar[bool] = ContextVar("headless", default=False)
CAPTCHA_SELECTOR = (
    "#captcha-verify-container-main-page, .captcha-verify-container, "
    "#captcha_container, #captcha_slide_button"
)


async def wait_for_captcha(page: Page, timeout_s: int = 300) -> None:
    """If a captcha is shown, wait until a human solves it in the open browser."""
    selector = CAPTCHA_SELECTOR
    if not await page.locator(selector).count():
        return
    if HEADLESS.get():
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
    # Wait for the results page itself, not a fixed amount of time.
    try:
        await page.locator("#search-tabs").wait_for(state="visible", timeout=20000)
    except Exception:
        log.warning("Search tabs did not appear")
    await wait_for_captcha(page)


VIDEO_TAB_RE = re.compile(r"^\s*(Videos|Video|Відео|Видео)\s*$", re.I)


async def open_videos_tab(page: Page, keyword: str, cap: ApiCapture) -> None:
    """Switch the search page to the "Videos" tab (tabs are plain divs in #search-tabs)."""
    await dismiss_popups(page)
    cap.search_items.clear()  # keep only what the Videos tab itself loads
    captchas_before = cap.verify_required
    tab = page.locator("#search-tabs").get_by_text(VIDEO_TAB_RE).first
    try:
        await tab.click(timeout=15000)
    except Exception as exc:
        log.warning("Videos tab not clickable (%s); opening it by URL", type(exc).__name__)
        await page.goto(f"{BASE_URL}/search/video?q={quote(keyword)}", wait_until="domcontentloaded")
    # Done when the Videos tab's search API answered (or TikTok asked for a captcha).
    await cap.wait_until(
        lambda: bool(cap.search_items) or cap.verify_required > captchas_before, timeout=20
    )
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
        have = len(cap.search_items)
        await page.mouse.wheel(0, random.randint(1200, 2000))
        # the next page of results arrives as another search API response
        await cap.wait_until(lambda have=have: len(cap.search_items) > have, timeout=6)
    return cap.search_items[:limit]


SCROLL_COMMENTS_JS = """() => {
    const list = document.querySelector('[class*="DivCommentListContainer"], [class*="CommentList"]');
    if (!list) return;
    const box = list.closest('[class*="Scroll"], [class*="Container"]') || list;
    box.scrollBy(0, 3000);
    list.scrollIntoView(false);
}"""


async def collect_comments(
    context: BrowserContext, cap: ApiCapture, video: dict, min_comments: int
) -> None:
    """Open the video page; the page itself calls /api/comment/list/ which we intercept."""
    if not video.get("url"):
        return
    page = await context.new_page()
    try:
        await page.goto(video["url"], wait_until="domcontentloaded")
        vid = video["video_id"]
        comments_tab = page.get_by_text(re.compile(r"^\s*Comments\s*$")).first
        try:  # the page is usable once its comment controls are rendered
            await page.locator(
                "[data-e2e='comment-icon'], [data-e2e='browse-comment']"
            ).first.wait_for(state="visible", timeout=20000)
        except Exception:
            log.warning("comment controls did not appear for %s", vid)
        await human_pause(0.8, 1.5)
        await wait_for_captcha(page)
        # The right panel opens on "You may like"; comments load when the
        # "Comments" tab (or the comment icon) is clicked. Guest pop-ups (login,
        # age gate, interests) can show up late, so retry a few times.
        for attempt in range(3):
            if vid in cap.comments:
                break
            await dismiss_popups(page)
            await wait_for_captcha(page)
            captchas_before = cap.verify_required
            btn = comments_tab
            if not await btn.count():
                btn = page.locator("[data-e2e='comment-icon'], [data-e2e='browse-comment']").first
            try:
                await btn.click(timeout=8000)
            except Exception as exc:
                log.warning("comment tab not clickable (try %d): %s", attempt + 1, type(exc).__name__)
                continue
            # the click makes the page call /api/comment/list/ - wait for that answer
            await cap.wait_until(
                lambda before=captchas_before: vid in cap.comments or cap.verify_required > before,
                timeout=10,
            )
        # Scroll the comment list a bit to trigger the next page if needed.
        for _ in range(3):
            have = len(cap.comments.get(vid, []))
            if have >= min_comments or not cap.comment_meta.get(vid, {}).get("has_more", True):
                break
            # Scroll inside the comment panel to make the page request the next page.
            await page.evaluate(SCROLL_COMMENTS_JS)
            await page.mouse.wheel(0, 1500)
            if not await cap.wait_until(lambda have=have: len(cap.comments.get(vid, [])) > have, timeout=6):
                break  # no new page of comments came
    finally:
        await page.close()
