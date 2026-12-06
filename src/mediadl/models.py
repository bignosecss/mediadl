"""Data models shared by the parser, downloader, and CLI."""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any


class MediaDLError(Exception):
    """Base class for user-facing failures."""


class NetworkBlockedError(MediaDLError):
    """A site kept resetting the connection or returned transient errors."""


class MediaUnavailableError(MediaDLError):
    """The requested media is missing, deleted, private, or otherwise inaccessible."""


class NoVideoError(MediaDLError):
    """The requested page does not contain a downloadable video."""


class DownloadError(MediaDLError):
    """A media URL could not be downloaded."""


class CookieLoadError(MediaDLError):
    """Cookies could not be read from the requested browser."""


class PinKind(StrEnum):
    VIDEO = "video"
    CAROUSEL = "carousel"
    STORY = "story"
    EMBED = "embed"
    IMAGE = "image"
    COLLECTION = "collection"
    PLAYLIST = "playlist"


@dataclass(frozen=True)
class MediaFile:
    """One downloadable rendition of a slot."""

    url: str
    format_id: str
    width: int | None = None
    height: int | None = None
    duration_ms: int | None = None
    thumbnail: str | None = None
    is_hls: bool = False

    @property
    def short_side(self) -> int | None:
        if self.width and self.height:
            return min(self.width, self.height)
        return self.height or self.width

    @property
    def duration_s(self) -> float | None:
        if self.duration_ms is None:
            return None
        return round(self.duration_ms / 1000, 3)

    @property
    def pixels(self) -> int:
        return (self.width or 0) * (self.height or 0)


@dataclass
class Slot:
    """One page of a carousel/story pin, or the single video of a pin."""

    index: int
    kind: str  # video | image | embed | unknown
    formats: list[MediaFile] = field(default_factory=list)
    title: str | None = None
    description: str | None = None
    link: str | None = None
    image_url: str | None = None
    embed_url: str | None = None
    slug: str | None = None

    def pick_format(self, quality: int = 720) -> MediaFile | None:
        """Pick the best format whose short side does not exceed *quality*.

        Pinterest labels portrait 720x900 media as ``V_720P``, so the short
        side is a better quality signal than ``height`` alone. If every direct
        format is above the requested quality we still return the smallest
        one: refusing to download is less useful than downloading the only
        rendition available.
        """
        direct = [item for item in self.formats if not item.is_hls]
        if direct:
            return _best_at_or_below(direct, quality) or _smallest(direct)
        hls = [item for item in self.formats if item.is_hls]
        if hls:
            return _best_at_or_below(hls, quality) or _smallest(hls)
        return None


def _best_at_or_below(items: list[MediaFile], quality: int) -> MediaFile | None:
    candidates = [item for item in items if (item.short_side or 0) <= quality]
    if not candidates:
        return None
    return max(candidates, key=lambda item: (item.short_side or 0, item.pixels, item.format_id))


def _smallest(items: list[MediaFile]) -> MediaFile:
    return min(items, key=lambda item: (item.short_side or 0, item.pixels, item.format_id))


@dataclass
class Uploader:
    name: str | None = None
    username: str | None = None
    uploader_id: str | None = None

    def to_dict(self) -> dict[str, str | None]:
        return {"name": self.name, "username": self.username, "id": self.uploader_id}


@dataclass
class Pin:
    pin_id: str
    source_url: str
    kind: PinKind
    provider: str | None = None
    extractor: str | None = None
    title: str | None = None
    description: str | None = None
    uploader: Uploader = field(default_factory=Uploader)
    domain: str | None = None
    created_at: str | None = None
    link: str | None = None
    board_name: str | None = None
    board_url: str | None = None
    slots: list[Slot] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def video_slots(self) -> list[Slot]:
        return [slot for slot in self.slots if slot.kind == "video"]

    def slot(self, index: int) -> Slot:
        for slot in self.slots:
            if slot.index == index:
                return slot
        raise IndexError(index)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pin_id": self.pin_id,
            "url": self.source_url,
            "kind": self.kind.value,
            "provider": self.provider,
            "extractor": self.extractor,
            "entries": len(self.slots),
            "title": self.title,
            "description": self.description,
            "uploader": self.uploader.to_dict(),
            "domain": self.domain,
            "created_at": self.created_at,
            "link": self.link,
            "board": {"name": self.board_name, "url": self.board_url},
            "slots": [
                {
                    "index": slot.index,
                    "kind": slot.kind,
                    "slug": slot.slug,
                    "duration_s": slot.formats[0].duration_s if slot.formats else None,
                    "width": slot.formats[0].width if slot.formats else None,
                    "height": slot.formats[0].height if slot.formats else None,
                }
                for slot in self.slots
            ],
        }


@dataclass
class DownloadedFile:
    slot: int | None
    filename: str
    path: Path
    size_bytes: int
    sha256: str
    url: str | None = None
    duration_s: float | None = None
    width: int | None = None
    height: int | None = None
    format_id: str | None = None
    method: str = "direct"  # direct | yt-dlp

    def to_dict(self, base_dir: Path | None = None) -> dict[str, Any]:
        local_path = str(self.path)
        if base_dir is not None:
            with contextlib.suppress(ValueError):
                local_path = str(self.path.relative_to(base_dir))
        return {
            "slot": self.slot,
            "filename": self.filename,
            "path": local_path,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
            "duration_s": self.duration_s,
            "width": self.width,
            "height": self.height,
            "format_id": self.format_id,
            "url": self.url,
            "method": self.method,
        }


@dataclass
class PinResult:
    pin: Pin
    output_dir: Path
    files: list[DownloadedFile]
    skipped: list[dict[str, Any]]
    failures: list[dict[str, Any]]
    manifest_path: Path | None
    fetched_at: str

    def to_dict(self) -> dict[str, Any]:
        payload = self.pin.to_dict()
        payload.update(
            {
                "fetched_at": self.fetched_at,
                "output_dir": str(self.output_dir),
                "manifest": str(self.manifest_path) if self.manifest_path else None,
                "files": [item.to_dict() for item in self.files],
                "skipped": self.skipped,
                "failures": self.failures,
                "total_size_bytes": sum(item.size_bytes for item in self.files),
            }
        )
        return payload


@dataclass
class CollectionResult:
    source_url: str
    title: str | None
    collection_dir: Path
    files: list[DownloadedFile]
    failures: list[dict[str, Any]]
    manifest_path: Path | None
    fetched_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": "collection",
            "url": self.source_url,
            "title": self.title,
            "fetched_at": self.fetched_at,
            "output_dir": str(self.collection_dir),
            "manifest": str(self.manifest_path) if self.manifest_path else None,
            "files": [item.to_dict() for item in self.files],
            "failures": self.failures,
            "total_size_bytes": sum(item.size_bytes for item in self.files),
        }
