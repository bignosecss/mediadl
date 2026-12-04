"""Generic source: any site yt-dlp can read, including X/Twitter."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..download import download_with_ytdlp, extract_info
from ..models import DownloadError, MediaFile, Pin, PinKind, Slot, Uploader
from ..parse import safe_path_component, slugify
from .base import (
    DownloadOptions,
    FetchOptions,
    SlotDownload,
    SourceError,
    UnsupportedSourceError,
)


def _text(value: Any) -> str | None:
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return None


def _int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _duration_ms(value: Any) -> int | None:
    try:
        return int(round(float(value) * 1000))
    except (TypeError, ValueError):
        return None


def _extractor_key(info: dict[str, Any]) -> str | None:
    value = info.get("extractor_key") or info.get("extractor")
    return _text(str(value)).lower() if value is not None else None


def _provider(info: dict[str, Any]) -> str | None:
    value = info.get("extractor") or info.get("extractor_key") or "generic"
    text = _text(str(value))
    return text.lower() if text else None


def _source_id(info: dict[str, Any]) -> str | None:
    # Twitter uses ``display_id`` for the tweet id and ``id`` for the media
    # id. The tweet id is what users recognise as the source.
    value = info.get("display_id") or info.get("id")
    text = _text(str(value)) if value is not None else None
    return safe_path_component(text) if text else None


def _entries(info: dict[str, Any]) -> list[dict[str, Any]] | None:
    raw = info.get("entries")
    if raw is None:
        return None
    return [entry for entry in raw if isinstance(entry, dict)]


def _is_hls(entry: dict[str, Any]) -> bool:
    protocol = (_text(entry.get("protocol")) or "").lower()
    format_id = (_text(entry.get("format_id")) or "").lower()
    return (
        "m3u8" in protocol
        or ".m3u8" in (_text(entry.get("url")) or "").lower()
        or ("hls" in format_id)
    )


class YtDlpSource:
    """Fallback source that delegates both metadata and downloads to yt-dlp."""

    name = "yt-dlp"

    def matches(self, url: str) -> bool:
        parsed = urlparse(url.strip())
        return parsed.scheme in {"http", "https"} and bool(parsed.netloc)

    def is_collection(self, url: str) -> bool:
        return False

    def fetch(self, url: str, options: FetchOptions) -> Pin:
        options.say(f"Reading {url} with yt-dlp…")
        try:
            info = extract_info(
                url,
                cookies_from_browser=options.cookies_from_browser,
                retries=options.retries,
                on_retry=options.on_retry,
            )
        except DownloadError as exc:
            if "unsupported url" in str(exc).lower():
                raise UnsupportedSourceError(
                    f"No downloader supports {url}. Pass an http(s) URL from a supported site."
                ) from exc
            raise
        return self._to_pin(info, url)

    def _to_pin(self, info: dict[str, Any], url: str) -> Pin:
        source_id = _source_id(info)
        if not source_id:
            raise SourceError(f"yt-dlp returned no id for {url}")

        entries = _entries(info)
        if not entries:
            entries = [info]

        pin_title = _text(info.get("title")) or _text(info.get("fulltitle"))
        single = len(entries) == 1
        slots = [
            self._slot(index, entry, pin_title, single=single)
            for index, entry in enumerate(entries)
        ]
        kind = PinKind.VIDEO if len(slots) == 1 else PinKind.PLAYLIST

        channel_id = info.get("channel_id")
        uploader_id = _text(str(channel_id)) if channel_id is not None else None
        pin = Pin(
            pin_id=source_id,
            source_url=_text(info.get("webpage_url")) or url,
            kind=kind,
            provider=_provider(info),
            extractor=_extractor_key(info),
            title=pin_title,
            description=_text(info.get("description")),
            uploader=Uploader(
                name=_text(info.get("uploader")) or _text(info.get("channel")),
                username=_text(info.get("uploader_id")),
                uploader_id=uploader_id or _text(info.get("uploader_id")),
            ),
            slots=slots,
            raw=info,
        )
        return pin

    def _slot(
        self,
        index: int,
        entry: dict[str, Any],
        pin_title: str | None,
        *,
        single: bool,
    ) -> Slot:
        page_url = _text(entry.get("webpage_url")) or _text(entry.get("original_url"))
        media_url = _text(entry.get("url")) or page_url
        title = _text(entry.get("title"))
        slug = slugify(title)
        if not slug and single:
            slug = slugify(pin_title)
        slug = slug or f"video{index:02d}"
        formats = [
            MediaFile(
                url=media_url or "",
                format_id=_text(entry.get("format_id")) or "best",
                width=_int(entry.get("width")),
                height=_int(entry.get("height")),
                duration_ms=_duration_ms(entry.get("duration")),
                thumbnail=_text(entry.get("thumbnail")),
                is_hls=_is_hls(entry),
            )
        ]
        return Slot(
            index=index,
            kind="video",
            formats=formats,
            title=title,
            description=_text(entry.get("description")),
            link=page_url,
            slug=slug,
        )

    def download_slot(
        self,
        pin: Pin,
        slot: Slot,
        dest: Path,
        options: DownloadOptions,
    ) -> SlotDownload:
        media = slot.formats[0] if slot.formats else None
        playlist_items = slot.index + 1 if len(pin.slots) > 1 else None
        options.say(f"Downloading slot {slot.index:02d} with yt-dlp → {dest.name}…")
        produced = download_with_ytdlp(
            pin.source_url,
            dest.parent,
            cookies_from_browser=options.cookies_from_browser,
            retries=options.retries,
            filename_stem=dest.stem,
            referer=None,
            playlist_items=playlist_items,
            on_retry=options.on_retry,
        )
        url = media.url if media is not None else pin.source_url
        return SlotDownload("yt-dlp", media, url, path=produced)

    def close(self) -> None:
        return None
