"""Source layer: one module per provider plus ordered resolution."""

from .base import (
    DownloadOptions,
    FetchOptions,
    SlotDownload,
    Source,
    SourceError,
    UnsupportedSourceError,
)
from .pinterest import PinterestSource
from .registry import resolve
from .ytdlp import YtDlpSource

__all__ = [
    "DownloadOptions",
    "FetchOptions",
    "PinterestSource",
    "SlotDownload",
    "Source",
    "SourceError",
    "UnsupportedSourceError",
    "YtDlpSource",
    "resolve",
]
