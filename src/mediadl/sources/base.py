"""Provider abstraction shared by every supported site."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..models import MediaDLError, MediaFile, Pin, Slot

RetryCallback = Callable[[int, int, str, float], None]
NoteCallback = Callable[[str], None]


class SourceError(MediaDLError):
    """A source could not fetch or download the requested media."""


class UnsupportedSourceError(SourceError):
    """No registered source knows how to handle the URL."""


@dataclass
class FetchOptions:
    """Runtime settings a source needs while reading metadata."""

    retries: int = 5
    cookies_from_browser: str | None = None
    on_retry: RetryCallback | None = None
    note: NoteCallback | None = None

    def say(self, message: str) -> None:
        if self.note is not None:
            self.note(message)


@dataclass
class DownloadOptions:
    """Runtime settings a source needs while downloading a slot."""

    quality: int = 720
    cookies_from_browser: str | None = None
    retries: int = 5
    on_retry: RetryCallback | None = None
    note: NoteCallback | None = None

    def say(self, message: str) -> None:
        if self.note is not None:
            self.note(message)


@dataclass
class SlotDownload:
    """What a source produced for one slot.

    ``media`` carries the format metadata for direct/yt-dlp video slots;
    ``url`` is the page or embed URL when there is no Pinterest-style format.
    ``path`` is the file that was actually written. It can differ from the
    requested destination when yt-dlp picks a different container
    (for example ``.webm`` instead of ``.mp4``).
    """

    method: str
    media: MediaFile | None = None
    url: str | None = None
    path: Path | None = None


class Source(Protocol):
    """One provider that can resolve, fetch, and download a URL."""

    name: str

    def matches(self, url: str) -> bool:
        """Return True when this source owns *url*."""

    def is_collection(self, url: str) -> bool:
        """Return True when *url* points at a multi-item board/channel."""

    def fetch(self, url: str, options: FetchOptions) -> Pin:
        """Read metadata into the shared ``Pin`` model."""

    def download_slot(
        self,
        pin: Pin,
        slot: Slot,
        dest: Path,
        options: DownloadOptions,
    ) -> SlotDownload:
        """Download one slot to *dest* and describe how it was fetched."""

    def close(self) -> None:
        """Release any network client this source opened."""
