"""Fetch and cache catalog thumbnails from the store's image host."""

from functools import lru_cache
from subprocess import PIPE, run
from urllib.parse import urlsplit

MAX_IMAGE_BYTES = 512 * 1024


@lru_cache(maxsize=128)
def fetch_thumbnail(source):
    url = urlsplit(source)
    if url.scheme != "https" or url.netloc != "img.softline.com":
        return None

    # Read only the catalog host and keep certificate verification enabled.
    result = run(
        ["curl", "-q", "--fail", "--silent", "--show-error", "--proto", "=https",
         "--connect-timeout", "3", "--max-time", "6", "--max-filesize", str(MAX_IMAGE_BYTES),
         "--url", source],
        stdout=PIPE, stderr=PIPE, check=True, timeout=7,
    )
    data = result.stdout
    if len(data) > MAX_IMAGE_BYTES:
        return None
    # The image host sometimes labels a PNG as image/jpg.
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", data
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", data
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", data
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp", data
    return None
