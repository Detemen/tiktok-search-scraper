"""TikTok search scraper.

Opens tiktok.com, searches a keyword, switches to the "Videos" tab and collects
the first N videos plus their first comments.

All data comes from intercepted TikTok API responses (Playwright network
interception). The DOM is used only for navigation.
"""

from .capture import ApiCapture
from .normalize import normalize_comment, normalize_video
from .scraper import run

__all__ = ["ApiCapture", "normalize_comment", "normalize_video", "run"]
