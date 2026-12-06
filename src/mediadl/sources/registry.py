"""Ordered source resolution: Pinterest, Douyin, then generic yt-dlp."""

from __future__ import annotations

from collections.abc import Callable

from ..api import PinterestAPI
from .base import Source, UnsupportedSourceError
from .douyin import DouyinSource
from .pinterest import PinterestSource
from .ytdlp import YtDlpSource


def resolve(
    url: str,
    *,
    pinterest_api_factory: Callable[[], PinterestAPI] | None = None,
) -> Source:
    """Return the first registered source that owns *url*.

    Order matters: Pinterest hosts match ``PinterestSource`` and Douyin hosts
    match ``DouyinSource`` before the generic source sees the URL, so those
    sites keep their dedicated paths instead of going through yt-dlp.
    """
    sources: list[Source] = [
        PinterestSource(pinterest_api_factory),
        DouyinSource(),
        YtDlpSource(),
    ]
    for source in sources:
        if source.matches(url):
            return source
    raise UnsupportedSourceError(
        f"Unsupported URL: {url}. Pass an http(s) URL from a supported site."
    )
