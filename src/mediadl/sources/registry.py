"""Ordered source resolution: Pinterest first, generic yt-dlp fallback."""

from __future__ import annotations

from collections.abc import Callable

from ..api import PinterestAPI
from .base import Source, UnsupportedSourceError
from .pinterest import PinterestSource
from .ytdlp import YtDlpSource


def resolve(
    url: str,
    *,
    pinterest_api_factory: Callable[[], PinterestAPI] | None = None,
) -> Source:
    """Return the first registered source that owns *url*.

    Order matters: Pinterest hosts match ``PinterestSource`` before the
    generic source sees the URL, so carousel/story pins keep their dedicated
    PinResource path instead of going through yt-dlp.
    """
    sources: list[Source] = [
        PinterestSource(pinterest_api_factory),
        YtDlpSource(),
    ]
    for source in sources:
        if source.matches(url):
            return source
    raise UnsupportedSourceError(
        f"Unsupported URL: {url}. Pass an http(s) URL from a supported site."
    )
