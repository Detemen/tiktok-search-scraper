"""CLI: python -m tiktok_scraper "python programming" [--headed]"""

from __future__ import annotations

import argparse
import asyncio
import logging
from pathlib import Path

from . import __doc__ as package_doc
from .scraper import run


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m tiktok_scraper", description=package_doc)
    ap.add_argument("keyword", nargs="?", default="python programming")
    ap.add_argument("--limit", type=int, default=5, help="number of videos (default 5)")
    ap.add_argument("--min-comments", type=int, default=20, help="comments to aim for per video")
    ap.add_argument("--out", type=Path, default=Path("output/result.json"))
    ap.add_argument(
        "--profile", type=Path, default=Path(".browser-profile-chrome"),
        help="Chrome profile directory (keeps cookies between runs)",
    )
    ap.add_argument(
        "--headed", action="store_true",
        help="show the browser window (use it if a captcha has to be solved by hand)",
    )
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    asyncio.run(run(args.keyword, args.limit, args.min_comments, args.out, not args.headed, args.profile))


if __name__ == "__main__":
    main()
