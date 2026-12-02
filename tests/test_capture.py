"""ApiCapture routing, de-duplication and captcha detection with fake responses."""

import asyncio
import json
from pathlib import Path

from tiktok_scraper import ApiCapture

FIXTURES = Path(__file__).parent / "fixtures"


class FakeResponse:
    def __init__(self, url: str, body, headers: dict | None = None, status: int = 200):
        self.url, self._body, self.headers, self.status = url, body, headers or {}, status

    async def json(self):
        if self._body is None:
            raise ValueError("empty body")
        return self._body


def feed(cap: ApiCapture, *responses: FakeResponse) -> None:
    async def go():
        for r in responses:
            await cap.on_response(r)
    asyncio.run(go())


def fixture(name: str) -> FakeResponse:
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return FakeResponse(data["url"], data["body"])


def test_search_items_are_collected_once():
    cap = ApiCapture()
    feed(cap, fixture("search_item_full.json"), fixture("search_item_full.json"))
    assert [i["id"] for i in cap.search_items] == [
        i["id"] for i in fixture("search_item_full.json")._body["item_list"]
    ]
    assert len(cap.raw) == 2


def test_comments_are_grouped_by_video_and_deduplicated():
    cap = ApiCapture()
    feed(cap, fixture("comment_list.json"), fixture("comment_list.json"))
    assert list(cap.comments) == ["7670171700356680983"]
    assert len(cap.comments["7670171700356680983"]) == 2
    assert cap.comment_meta["7670171700356680983"] == {"total": 53, "has_more": True}


def test_top_tab_and_unrelated_responses_are_not_results():
    cap = ApiCapture()
    feed(
        cap,
        FakeResponse("https://www.tiktok.com/api/search/general/full/?q=x",
                     {"data": [{"item": {"id": "1"}}]}),
        FakeResponse("https://www.tiktok.com/api/recommend/item_list/", {"itemList": []}),
    )
    assert cap.search_items == []
    assert [r["url"] for r in cap.raw] == ["https://www.tiktok.com/api/search/general/full/?q=x"]


def test_verification_header_is_counted_as_captcha():
    cap = ApiCapture()
    feed(cap, FakeResponse("https://www.tiktok.com/api/search/item/full/?q=x", None,
                           headers={"bdturing-verify": '{"type":"verify"}'}))
    assert cap.verify_required == 1
    assert cap.search_items == []


def test_wait_until_wakes_up_on_matching_response():
    async def go():
        cap = ApiCapture()
        waiter = asyncio.ensure_future(
            cap.wait_until(lambda: "7670171700356680983" in cap.comments, timeout=5)
        )
        await asyncio.sleep(0.05)
        assert not waiter.done()  # nothing arrived yet
        await cap.on_response(fixture("comment_list.json"))
        return await asyncio.wait_for(waiter, 1)

    assert asyncio.run(go()) is True


def test_wait_until_times_out_with_false():
    async def go():
        return await ApiCapture().wait_until(lambda: False, timeout=0.1)

    assert asyncio.run(go()) is False
