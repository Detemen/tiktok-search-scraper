"""Offline tests on recorded TikTok API responses (no browser, no network)."""

import json
from pathlib import Path

from tiktok_scraper import normalize_comment, normalize_video

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def test_normalize_video_from_search_api():
    item = load("search_item_full.json")["body"]["item_list"][0]
    v = normalize_video(item)

    assert v["video_id"] == "7670171700356680983"
    assert v["url"] == "https://www.tiktok.com/@zece_la_info/video/7670171700356680983"
    assert v["author"]["username"] == "zece_la_info"
    assert v["created_at"] == "2026-08-04T13:43:44+00:00"
    # counters come from statsV2 (strings) and are converted to int
    assert v["stats"] == {
        "plays": 81700, "likes": 2569, "comments": 53,
        "shares": 1915, "saves": 889, "reposts": 0,
    }
    assert v["media"]["cover"].startswith("https://")
    assert v["description"]
    assert "python" in v["hashtags"]


def test_stats_fall_back_to_stats_when_v2_missing():
    item = {"id": "1", "stats": {"playCount": 10, "diggCount": 2}, "author": {}}
    v = normalize_video(item)
    assert v["stats"]["plays"] == 10
    assert v["stats"]["likes"] == 2
    assert v["url"] is None  # no author -> no canonical URL


def test_normalize_comment_from_comment_api():
    c = normalize_comment(load("comment_list.json")["body"]["comments"][0])

    assert c["comment_id"] == "7670619201258160898"
    assert c["text"]
    assert c["likes"] == 2
    assert c["created_at"] == "2026-08-05T18:40:20+00:00"
    assert c["author"]["username"] == "prisacariuadrian"
