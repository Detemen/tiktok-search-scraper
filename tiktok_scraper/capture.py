"""Collects TikTok API responses seen by the browser (network interception)."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from playwright.async_api import BrowserContext, Response

from .config import COMMENT_API, SEARCH_API, TOP_SEARCH_API

log = logging.getLogger("tiktok")


@dataclass
class ApiCapture:
    """Collects JSON bodies of TikTok API responses seen by the page.

    Navigation code does not sleep "long enough" for data to show up: it calls
    :meth:`wait_until` with a condition (e.g. "comments of video X arrived") and is
    woken up as soon as a matching response has been parsed.
    """

    search_items: list[dict] = field(default_factory=list)
    comments: dict[str, list[dict]] = field(default_factory=dict)  # aweme_id -> comments
    comment_meta: dict[str, dict] = field(default_factory=dict)  # aweme_id -> {total, has_more}
    raw: list[dict] = field(default_factory=list)  # for debugging / audit
    verify_required: int = 0  # API answers that were empty because of a captcha
    keep_raw: bool = True
    _changed: asyncio.Condition = field(default_factory=asyncio.Condition, repr=False)
    _tasks: set[asyncio.Task] = field(default_factory=set, repr=False)

    # -- wiring ------------------------------------------------------------- #
    def attach(self, context: BrowserContext) -> None:
        """Listen to every response of the browser context (all tabs)."""
        context.on("response", self._spawn)

    def _spawn(self, response: Response) -> None:
        # Playwright event handlers are sync; parse the body in a tracked task
        # so that nothing is lost and drain() can wait for the work in flight.
        task = asyncio.ensure_future(self.on_response(response))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        """Wait until every response already seen has been parsed."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def wait_until(self, condition: Callable[[], bool], timeout: float) -> bool:
        """Block until `condition()` is true (re-checked after each API response)."""
        async with self._changed:
            try:
                await asyncio.wait_for(self._changed.wait_for(condition), timeout)
            except TimeoutError:
                pass
            return condition()

    async def on_response(self, response: Response) -> None:
        try:
            await self._handle(response)
        finally:
            async with self._changed:
                self._changed.notify_all()

    # -- parsing ------------------------------------------------------------ #
    async def _handle(self, response: Response) -> None:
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


