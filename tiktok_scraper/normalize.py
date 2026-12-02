"""Maps raw TikTok API objects to a flat, documented JSON shape."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .config import BASE_URL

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
