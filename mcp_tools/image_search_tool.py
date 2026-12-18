# image_search_tool.py
"""Image search MCP server for remote xiaozhi devices.

Turns a keyword into small JPEG URLs the device can download itself:

    user -> model -> search_images("橘猫") -> url
         -> device tool self.screen.preview_image(url) -> picture on screen

Bing's public image search page is parsed, so no API key is needed. The device
has little PSRAM and its LVGL build cannot scale images while decoding, so only
320x320 thumbnails (~20 KB) are returned, and every URL is downloaded once here
to make sure it works without a Referer header.

If Bing changes its markup or starts challenging these requests, this module is
the only place that needs updating.
"""
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request

from fastmcp import FastMCP

logger = logging.getLogger("ImageSearch")

mcp = FastMCP("ImageSearch")

SEARCH_URL = "https://www.bing.com/images/search"
THUMB_SIZE = 320  # device screen is 240x320, bigger results only cost PSRAM
MAX_CANDIDATES = 12  # results probed before giving up
FETCH_TIMEOUT = 8
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


def _fetch(url, timeout=FETCH_TIMEOUT):
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, response.headers.get("Content-Type", ""), response.read()


def _parse_results(html):
    """Yield {turl, murl, title} from the JSON blob embedded in each result block."""
    for block in re.findall(r'm="(\{.*?\})"', html):
        text = block.replace("&quot;", '"').replace("&amp;", "&")
        turl = re.search(r'"turl":"(.*?)"', text)
        if not turl:
            continue
        murl = re.search(r'"murl":"(.*?)"', text)
        title = re.search(r'"t":"(.*?)"', text)
        yield {
            "turl": turl.group(1),
            "murl": murl.group(1) if murl else "",
            "title": title.group(1) if title else "",
        }


def _thumb(turl):
    sep = "&" if "?" in turl else "?"
    return f"{turl}{sep}w={THUMB_SIZE}&h={THUMB_SIZE}&c=7&qlt=80"


def _is_image(head):
    return head[:3] == b"\xff\xd8\xff" or head[:8] == b"\x89PNG\r\n\x1a\n" or head[:3] == b"GIF"


def _downloadable(url):
    try:
        status, content_type, body = _fetch(url)
    except (urllib.error.URLError, OSError) as exc:
        logger.warning("thumbnail check failed %s: %s", url, exc)
        return False
    return status == 200 and content_type.startswith("image/") and _is_image(body)


@mcp.tool()
def search_images(query: str, count: int = 3) -> dict:
    """Search pictures for 'query' and return small, directly downloadable image URLs.

    Call this whenever the user asks to see, show, find or search for a picture,
    photo or meme. Then pass the returned url to the device tool
    self.screen.preview_image(url=...) and briefly describe the picture.
    Never read the URL aloud.
    """
    keyword = (query or "").strip()
    if not keyword:
        return {"success": False, "message": "query is empty"}
    want = max(1, min(int(count or 3), 5))

    url = (
        f"{SEARCH_URL}?q={urllib.parse.quote(keyword)}"
        f"&form=HDRSC2&first=1&count=20&adlt=strict"
    )
    try:
        status, _, body = _fetch(url)
    except (urllib.error.URLError, OSError) as exc:
        return {"success": False, "message": f"image search failed: {exc}"}
    if status != 200:
        return {"success": False, "message": f"image search returned HTTP {status}"}

    images = []
    seen = set()
    for item in _parse_results(body.decode("utf-8", "ignore")):
        turl = item["turl"]
        if "explicit.bing.net" in turl or turl in seen:
            continue
        seen.add(turl)
        for candidate in (_thumb(turl), turl):
            if _downloadable(candidate):
                images.append(
                    {
                        "url": candidate,
                        "title": item["title"][:80],
                        "original_url": item["murl"],
                    }
                )
                break
        if len(images) >= want or len(seen) >= MAX_CANDIDATES:
            break

    if not images:
        return {"success": False, "message": f"no downloadable image found for: {keyword}"}

    logger.info("returned %d image(s) for %r", len(images), keyword)
    return {
        "success": True,
        "query": keyword,
        "images": images,
        "instruction": (
            "Show the first image with the device tool self.screen.preview_image(url=images[0].url), "
            "then describe it in one short sentence. Do not read the URL aloud."
        ),
    }


if __name__ == "__main__":
    mcp.run(transport="stdio")
