"""The whole flow: search -> Videos tab -> videos -> comments -> JSON."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, datetime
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


def save_result(out: Path, result: dict, raw: list[dict]) -> Path:
    """Write the normalized result and the raw API dump next to it."""
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    raw_path = out.with_name(out.stem + "_raw_api.json")
    raw_path.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
    return raw_path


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
        cap.attach(context)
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
        await cap.drain()  # finish parsing responses that are still in flight

    result = {
        "keyword": keyword,
        "collected_at": datetime.now(tz=UTC).isoformat(),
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
    raw_path = await asyncio.to_thread(save_result, out, result, cap.raw)
    log.info("Saved %d videos -> %s (raw API dump: %s)", len(videos), out, raw_path)
    return result
