# TikTok search scraper (Playwright, API interception)

[Українська версія](README.uk.md)

Opens tiktok.com, searches a keyword through the search box, switches to the
**Videos** tab and collects the first 5 videos plus their first comments.

**All data comes from intercepted TikTok web API responses.** The DOM is used
only to move around the site: typing the query, clicking the "Videos" tab,
opening video pages and the "Comments" tab, closing pop-ups.

| What | API endpoint (intercepted) |
|---|---|
| Videos of the "Videos" tab | `GET /api/search/item/full/` |
| Comments of a video | `GET /api/comment/list/?aweme_id=…` |

The result is in [`output/result.json`](output/result.json) (normalized), and every raw
API body the script used is in [`output/result_raw_api.json`](output/result_raw_api.json).

## Run

Requires Python 3.11+ and **Google Chrome** installed (falls back to Playwright's
Chromium if Chrome is missing, see "Anti-bot notes" for why Chrome).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium        # only needed for the fallback

python -m tiktok_scraper "python programming"            # headless (default)
python -m tiktok_scraper "python programming" --headed   # visible window
```

Options: `--limit 5` (videos), `--min-comments 20` (scroll the comment list until
this many are loaded, if the video has them), `--out output/result.json`,
`--profile .browser-profile-chrome` (Chrome profile, keeps cookies between runs).

From code:

```python
import asyncio
from tiktok_scraper import run

result = asyncio.run(run("python programming", limit=5, headless=True))
```

Tests (offline, on recorded API responses, no browser needed) and lint:

```bash
pip install -r requirements-dev.txt     # or: pip install -e ".[dev]"
pytest
ruff check .
```

A run takes about 2 minutes on a fresh profile (most of it is TikTok's first-visit
pop-ups and short human-like pauses between clicks).

## Flow

1. Start Chrome with its own profile (`.browser-profile-chrome/`) and attach Playwright over CDP.
2. Subscribe to every network response of the browser context (`context.on("response")`);
   `ApiCapture` keeps JSON bodies of the search and comment endpoints.
3. `https://www.tiktok.com` → close guest pop-ups → open the sidebar search box,
   type the keyword, press Enter.
4. Click the **Videos** tab. The search list is reset right before the click, so only
   `/api/search/item/full/` answers produced by the Videos tab are used
   (the "Top" tab's `/api/search/general/full/` is ignored).
5. Scroll until the API has returned at least 5 videos, take the first 5 in API order.
6. For each video open its page and click **Comments**; the page calls
   `/api/comment/list/`, which is intercepted. The comment list is scrolled to load
   more pages until `--min-comments` or `has_more = false`.
7. Normalize and write the JSON.

**Waiting is event-driven.** Steps never sleep "long enough" for data: after a click
the code waits for the matching API answer —
`ApiCapture.wait_until(lambda: video_id in cap.comments, timeout=10)` is woken up by
an `asyncio.Condition` as soon as a response is parsed. Response handlers run as
tracked tasks, and `ApiCapture.drain()` waits for the ones still in flight before
the JSON is written. Random pauses remain only between "human" actions (anti-bot).

**Fallbacks.** If the search box or the Videos tab cannot be clicked after retries
(e.g. TikTok changed the layout), the script opens the same page by its URL
(`/search?q=…`, `/search/video?q=…`) and logs a warning. Data still comes only from
the API. In the runs that produced `output/` both were reached by clicks.

## Output structure

```jsonc
{
  "keyword": "python programming",
  "collected_at": "2026-12-02T13:56:04+00:00",
  "source": "TikTok web API responses intercepted with Playwright",
  "videos": [
    {
      "video_id": "7670171700356680983",
      "url": "https://www.tiktok.com/@zece_la_info/video/7670171700356680983",
      "description": "…",
      "created_at": "2026-08-04T13:43:44+00:00",
      "create_time_unix": 1785851024,
      "author": { "id", "username", "nickname", "verified", "avatar", "signature", "sec_uid" },
      "author_stats": { "followerCount", "heartCount", "videoCount", … },
      "stats": { "plays", "likes", "comments", "shares", "saves", "reposts" },
      "media": { "cover", "origin_cover", "dynamic_cover", "play_url", "download_url",
                 "duration_sec", "width", "height", "ratio", "image_post" },
      "music": { "id", "title", "author", "original", "play_url" },
      "hashtags": ["python", …], "challenges": […], "location": null,
      "is_ad": false, "duet_enabled": true, "stitch_enabled": true,
      "comments_meta": { "total": 53, "has_more": true },   // from the comment API
      "comments": [                                          // comments of THIS video
        {
          "comment_id": "7670619201258160898",
          "text": "…",
          "created_at": "2026-08-05T18:40:20+00:00",
          "create_time_unix": 1785955220,
          "likes": 2, "reply_count": 3, "is_author_liked": true, "language": "ro",
          "author": { "id", "username", "nickname", "avatar" }
        }
      ]
    }
  ]
}
```

Comments are nested inside their video, so the video ↔ comment relation is explicit.
Counters are taken from `statsV2` (strings, no overflow) with a fallback to `stats`.
Fields not mapped into the normalized file are still available in `result_raw_api.json`.

## Anti-bot notes / captcha

* **Real Chrome over CDP instead of a Playwright-launched browser.** With a browser
  started by Playwright, TikTok answers the search API with `200` + **empty body**
  and a `bdturing-verify` header (a "whirl" slider captcha request), and the page only
  shows "Something went wrong". The script therefore starts the installed Google Chrome
  as a normal process (no automation switches, persistent profile) and attaches
  Playwright to it via `connect_over_cdp`. With this setup no captcha was shown in my runs.
* In headless mode Chrome sends `HeadlessChrome` in the User-Agent; the script replaces
  it with the regular UA of the same Chrome version.
* Random pauses and per-character typing between actions.
* **Captcha is not solved automatically.** It is detected both in the DOM
  (`#captcha-verify-container-main-page`, …) and through the `bdturing-verify` response
  header. With `--headed` the script waits up to 5 minutes for a human to solve it and
  continues; in headless mode it stops with a message to re-run with `--headed`. Cookies
  stay in the profile, so after one manual solve later runs usually pass.
* Guest pop-ups are closed so the clicks work: cookie banner, "Got it" onboarding, the
  "Log in to TikTok" modal (Skip), the age gate (an adult birthday is entered), the
  "What would you like to watch" picker and the "Log in to see more search results" wall.
  TikTok also marks `#app` as `inert` under its modals; the attribute is removed.
  None of this touches the collected data — it only comes from the API.

## Scaling this to production

This solution follows the task (one browser, UI navigation). For a data product
I would change the following:

* **Fewer browsers, more HTTP.** Use the browser only to obtain a valid session
  (`msToken`, `ttwid`, `s_v_web_id` cookies, device id) and to compute request
  signatures (`X-Bogus` / `X-Gnarly`, e.g. by calling TikTok's own signing function
  in an open page). Then call `/api/search/item/full/` and `/api/comment/list/`
  directly with an async HTTP client (`httpx`/`curl_cffi` with a Chrome TLS fingerprint).
  This is about 10–50× cheaper than rendering pages.
* **Session pool.** Many profiles/sessions, each bound to its own residential or
  mobile proxy with matching timezone/locale; health checks, cool-down after a
  `bdturing-verify` answer, retirement of burnt sessions.
* **Captcha as a signal.** Count `bdturing-verify` per proxy/session, back off
  automatically, and route the rest to a solving service only if the business case needs it.
* **Queue and workers.** Keywords/video ids go into a queue (Redis/SQS); workers
  are stateless, results are idempotent by `video_id`/`comment_id`, retries use
  exponential backoff.
* **Pagination.** Search uses `offset`/`cursor`, comments use `cursor` + `has_more`;
  replies come from `/api/comment/list/reply/`.
* **Storage and monitoring.** Raw responses to object storage (re-parse without
  re-scraping), normalized rows to a DB; metrics: success rate, captcha rate,
  latency, items per request; alerts on schema changes (`pydantic` models on the raw API).

## Project layout

```
tiktok_scraper/
  __main__.py     CLI (python -m tiktok_scraper)
  scraper.py      the flow: search -> Videos tab -> videos -> comments -> JSON
  browser.py      starts Google Chrome and attaches Playwright over CDP
  capture.py      ApiCapture: intercepts and groups API responses
  normalize.py    raw API objects -> output JSON shape
  navigation.py   pop-ups, search box, tabs, comment panel, captcha wait (DOM only)
  config.py       base URL and API endpoint paths
tests/
  fixtures/       trimmed real responses of /api/search/item/full/ and /api/comment/list/
  test_normalize.py, test_capture.py
pyproject.toml    package metadata, ruff and pytest config
output/
  result.json          result of a run for "python programming" (5 videos, 77 comments)
  result_raw_api.json  raw intercepted API responses of that run
```
