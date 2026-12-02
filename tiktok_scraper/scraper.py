"""The whole flow: search -> Videos tab -> videos -> comments -> JSON."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from playwright.async_api import async_playwright

from .browser import open_browser
from .capture import ApiCapture
from .navigation import (
    HEADLESS,
    collect_comments,
    collect_search_results,
    human_pause,
    open_videos_tab,
    search_keyword,
)
from .normalize import normalize_comment, normalize_video

log = logging.getLogger("tiktok")


async def run(
    keyword: str,
    limit: int = 5,
    min_comments: int = 20,
    out: Path = Path("output/result.json"),
    headless: bool = True,
    profile: Path = Path(".browser-profile-chrome"),
) -> dict:
    """Search `keyword`, collect `limit` videos with comments and write `out`."""
    HEADLESS.set(headless)
    cap = ApiCapture()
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
