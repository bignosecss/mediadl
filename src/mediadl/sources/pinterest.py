"""Pinterest source: PinResource for pins, yt-dlp for boards."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ..api import PinterestAPI
from ..download import (
    PINTEREST_REFERER,
    download_media,
    download_with_ytdlp,
)
from ..models import MediaDLError, MediaFile, MediaUnavailableError, Pin, PinKind, Slot
from ..parse import (
    canonical_pin_url,
    is_collection_url,
    is_pinterest_host,
    pin_id_from_url,
)
from .base import (
    DownloadOptions,
    FetchOptions,
    SlotDownload,
    SourceError,
)


class PinterestSource:
    """Pinterest pins use the PinResource endpoint; carousels keep their own path.

    The API client is created lazily so ``--cookies-from-browser`` is only
    asked for Pinterest cookies when a Pinterest URL is actually fetched.
    """

    name = "pinterest"

    def __init__(self, api_factory: Callable[[], PinterestAPI] | None = None) -> None:
        self._api_factory = api_factory
        self._api: PinterestAPI | None = None

    @property
    def api(self) -> PinterestAPI:
        if self._api is None:
            self._api = self._api_factory() if self._api_factory is not None else PinterestAPI()
        return self._api

    def matches(self, url: str) -> bool:
        return is_pinterest_host(url)

    def is_collection(self, url: str) -> bool:
        return is_collection_url(url)

    def fetch(self, url: str, options: FetchOptions) -> Pin:
        pin_id = pin_id_from_url(url)
        if pin_id is None:
            options.say(f"Resolving {url}…")
            url = self.api.resolve_url(url)
            pin_id = pin_id_from_url(url)
        if pin_id is None:
            raise MediaUnavailableError(
                f"Could not find a pin id in {url}. Use a /pin/<id>/ or board URL."
            )
        options.say(f"Reading pin {pin_id}…")
        pin = self.api.fetch_pin(pin_id, source_url=url)
        pin.provider = "pinterest"
        pin.extractor = None
        return pin

    def download_slot(
        self,
        pin: Pin,
        slot: Slot,
        dest: Path,
        options: DownloadOptions,
    ) -> SlotDownload:
        if slot.kind == "embed":
            return self._download_embed(slot, dest, options)
        if slot.kind != "video":
            raise SourceError(f"Slot {slot.index} on pin {pin.pin_id} has no video.")

        media = slot.pick_format(options.quality)
        if media is None:
            raise SourceError(f"Slot {slot.index} on pin {pin.pin_id} has no downloadable format.")

        if pin.kind is PinKind.VIDEO:
            return self._download_ordinary_pin(pin, slot, media, dest, options)

        options.say(f"Downloading slot {slot.index:02d} → {dest.name}…")
        method, path = download_media(
            self.api.client,
            media,
            dest,
            cookies_from_browser=options.cookies_from_browser,
            retries=options.retries,
            referer=PINTEREST_REFERER,
            on_retry=options.on_retry,
        )
        return SlotDownload(method, media, media.url, path=path)

    def _download_ordinary_pin(
        self,
        pin: Pin,
        slot: Slot,
        media: MediaFile,
        dest: Path,
        options: DownloadOptions,
    ) -> SlotDownload:
        options.say(f"Downloading pin with yt-dlp → {dest.name}…")
        try:
            path = self._download_with_ytdlp(canonical_pin_url(pin.pin_id), dest, options)
            return SlotDownload("yt-dlp", media, media.url, path=path)
        except MediaDLError as exc:
            # The PinResource video_list remains a reliable fallback for
            # ordinary pins when yt-dlp is blocked.
            options.say(f"yt-dlp failed, falling back to the PinResource video_list: {exc}")
            method, path = download_media(
                self.api.client,
                media,
                dest,
                cookies_from_browser=options.cookies_from_browser,
                retries=options.retries,
                referer=PINTEREST_REFERER,
                on_retry=options.on_retry,
            )
            return SlotDownload(method, media, media.url, path=path)

    def _download_embed(
        self,
        slot: Slot,
        dest: Path,
        options: DownloadOptions,
    ) -> SlotDownload:
        if not slot.embed_url:
            raise SourceError(f"Slot {slot.index} has no embed URL.")
        options.say(f"Downloading embedded video → {dest.name}…")
        path = self._download_with_ytdlp(slot.embed_url, dest, options)
        return SlotDownload("yt-dlp", None, slot.embed_url, path=path)

    def _download_with_ytdlp(self, url: str, dest: Path, options: DownloadOptions) -> Path:
        return download_with_ytdlp(
            url,
            dest.parent,
            cookies_from_browser=options.cookies_from_browser,
            retries=options.retries,
            filename_stem=dest.stem,
            referer=PINTEREST_REFERER,
            on_retry=options.on_retry,
        )

    def close(self) -> None:
        if self._api is not None:
            self._api.close()
            self._api = None
