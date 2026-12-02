"""Constants shared by the modules."""

BASE_URL = "https://www.tiktok.com"

# API endpoints we care about (path fragments).
# /api/search/item/full/ is what the "Videos" tab calls; /api/search/general/full/
# belongs to the "Top" tab and is only kept in the raw dump.
SEARCH_API = ("/api/search/item/full/",)
TOP_SEARCH_API = "/api/search/general/full/"
COMMENT_API = "/api/comment/list/"
