from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from mediadl.download import PINTEREST_REFERER, _ytdl_options
from mediadl.models import Pin, PinKind
from mediadl.parse import build_filename
from mediadl.sources import (
    DouyinSource,
    DownloadOptions,
    FetchOptions,
    PinterestSource,
    UnsupportedSourceError,
    YtDlpSource,
    resolve,
)
from mediadl.sources import pinterest as pinterest_source
from mediadl.sources import ytdlp as ytdlp_source

X_URL = "https://x.com/example_user/status/1234567890123456789"

SINGLE_VIDEO = {
    "id": "2234567890123456789",
    "display_id": "1234567890123456789",
    "title": "Example post title",
    "description": "Example description https://example.com/original",
    "uploader": "Example Creator",
    "uploader_id": "example_user",
    "channel_id": "1234567890",
    "duration": 34.453,
    "width": 1080,
    "height": 1350,
    "thumbnail": "https://example.com/thumb.jpg",
    "webpage_url": X_URL,
    "extractor": "twitter",
    "extractor_key": "Twitter",
    "format_id": "hls-7727+hls-audio-128000-Audio",
    "protocol": "m3u8_native+m3u8_native",
    "_type": "video",
}

PLAYLIST = {
    "id": "1234567890123456789",
    "display_id": "1234567890123456789",
    "title": "Example thread",
    "webpage_url": X_URL,
    "extractor": "twitter",
    "extractor_key": "Twitter",
    "_type": "playlist",
    "entries": [
        {
            "id": "entry-a",
            "display_id": "1234567890123456789",
            "title": "Example clip one",
            "duration": 4.0,
            "width": 720,
            "height": 1280,
            "webpage_url": X_URL,
            "format_id": "hls-1",
            "protocol": "m3u8_native",
        },
        {
            "id": "entry-b",
            "display_id": "1234567890123456789",
            "title": "Example clip two",
            "duration": 8.5,
            "width": 1080,
            "height": 1920,
            "webpage_url": X_URL,
            "format_id": "hls-2",
            "protocol": "m3u8_native",
        },
    ],
}


@pytest.mark.parametrize(
    ("url", "source_type"),
    [
        ("https://www.pinterest.com/pin/1234567890123456789/", PinterestSource),
        ("https://www.pinterest.ca/example-user/example-board/", PinterestSource),
        (
            "https://www.douyin.com/video/7714774063885673593",
            DouyinSource,
        ),
        ("https://v.douyin.com/example/", DouyinSource),
        (X_URL, YtDlpSource),
        (
            "https://twitter.com/example_user/status/1234567890123456789",
            YtDlpSource,
        ),
        ("https://t.co/example", YtDlpSource),
    ],
)
def test_resolve_routes_urls(url: str, source_type: type) -> None:
    source = resolve(url)
    assert isinstance(source, source_type)


def test_resolve_knows_pinterest_boards() -> None:
    source = resolve("https://www.pinterest.com/example-user/example-board/")
    assert source.is_collection("https://www.pinterest.com/example-user/example-board/")
    assert not source.is_collection("https://www.pinterest.com/pin/1234567890123456789/")


@pytest.mark.parametrize("url", ["not a url", "mailto:someone@example.com", ""])
def test_resolve_rejects_unsupported_input(url: str) -> None:
    with pytest.raises(UnsupportedSourceError):
        resolve(url)


def test_ytdlp_maps_single_video(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ytdlp_source, "extract_info", lambda *args, **kwargs: SINGLE_VIDEO)
    pin = YtDlpSource().fetch(X_URL, FetchOptions())

    assert pin.pin_id == "1234567890123456789"
    assert pin.kind is PinKind.VIDEO
    assert pin.provider == "twitter"
    assert pin.extractor == "twitter"
    assert pin.title == "Example post title"
    assert pin.uploader.name == "Example Creator"
    assert pin.uploader.username == "example_user"
    assert len(pin.slots) == 1

    slot = pin.slots[0]
    assert slot.index == 0
    assert slot.kind == "video"
    assert slot.slug == "example-post-title"
    assert slot.formats[0].duration_s == 34.453
    assert (slot.formats[0].width, slot.formats[0].height) == (1080, 1350)
    assert slot.formats[0].is_hls is True
    assert build_filename(pin.pin_id, 0, slot.slug) == (
        "1234567890123456789_slot00_example-post-title.mp4"
    )

    payload = pin.to_dict()
    assert payload["provider"] == "twitter"
    assert payload["extractor"] == "twitter"
    assert payload["entries"] == 1


def test_ytdlp_maps_playlist_entries_to_slots(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ytdlp_source, "extract_info", lambda *args, **kwargs: PLAYLIST)
    pin = YtDlpSource().fetch(X_URL, FetchOptions())

    assert pin.kind is PinKind.PLAYLIST
    assert [slot.index for slot in pin.slots] == [0, 1]
    assert [slot.slug for slot in pin.slots] == ["example-clip-one", "example-clip-two"]
    assert [slot.formats[0].duration_s for slot in pin.slots] == [4.0, 8.5]
    assert pin.to_dict()["entries"] == 2


def test_ytdlp_single_download_uses_page_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ytdlp_source, "extract_info", lambda *args, **kwargs: SINGLE_VIDEO)
    pin = YtDlpSource().fetch(X_URL, FetchOptions())
    calls: list[dict] = []

    def fake_download(url, out_dir: Path, **kwargs) -> Path:
        calls.append({"url": url, **kwargs})
        dest = out_dir / f"{kwargs['filename_stem']}.mp4"
        dest.write_bytes(b"x-video")
        return dest

    monkeypatch.setattr(ytdlp_source, "download_with_ytdlp", fake_download)
    source = YtDlpSource()

    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "1234567890123456789_slot00_example-post-title.mp4"
        outcome = source.download_slot(pin, pin.slots[0], dest, DownloadOptions())
        assert dest.read_bytes() == b"x-video"
    assert outcome.method == "yt-dlp"
    assert outcome.path == dest
    assert calls[0]["url"] == X_URL
    assert calls[0]["playlist_items"] is None
    assert calls[0]["referer"] is None


def test_ytdlp_playlist_slot_uses_one_based_playlist_items(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ytdlp_source, "extract_info", lambda *args, **kwargs: PLAYLIST)
    pin = YtDlpSource().fetch(X_URL, FetchOptions())
    calls: list[dict] = []

    def fake_download(url, out_dir: Path, **kwargs) -> Path:
        calls.append({"url": url, **kwargs})
        dest = out_dir / f"{kwargs['filename_stem']}.mp4"
        dest.write_bytes(b"second")
        return dest

    monkeypatch.setattr(ytdlp_source, "download_with_ytdlp", fake_download)

    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "1234567890123456789_slot01_example-clip-two.mp4"
        source = YtDlpSource()
        outcome = source.download_slot(pin, pin.slots[1], dest, DownloadOptions())
        assert outcome.path == dest
    assert calls[0]["playlist_items"] == 2


def test_ytdlp_keeps_the_produced_container_extension(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ytdlp_source, "extract_info", lambda *args, **kwargs: SINGLE_VIDEO)
    pin = YtDlpSource().fetch(X_URL, FetchOptions())

    def fake_download(url, out_dir: Path, **kwargs) -> Path:
        produced = out_dir / f"{kwargs['filename_stem']}.webm"
        produced.write_bytes(b"webm-data")
        return produced

    monkeypatch.setattr(ytdlp_source, "download_with_ytdlp", fake_download)

    with tempfile.TemporaryDirectory() as tmp:
        requested = Path(tmp) / "1234567890123456789_slot00_example-post-title.mp4"
        source = YtDlpSource()
        outcome = source.download_slot(pin, pin.slots[0], requested, DownloadOptions())
        assert outcome.path is not None
        assert outcome.path.suffix == ".webm"
        assert not requested.exists()


def test_ytdlp_reports_unsupported_url(monkeypatch: pytest.MonkeyPatch) -> None:
    from mediadl.models import DownloadError

    def fail(*args, **kwargs):
        raise DownloadError("yt-dlp read failed: Unsupported URL: https://example.com/x")

    monkeypatch.setattr(ytdlp_source, "extract_info", fail)
    with pytest.raises(UnsupportedSourceError, match="No downloader supports"):
        YtDlpSource().fetch("https://example.com/x", FetchOptions())


def test_pinterest_source_sends_referer(monkeypatch: pytest.MonkeyPatch, video_pin: Pin) -> None:
    calls: list[dict] = []

    def fake_download(url, out_dir: Path, **kwargs) -> Path:
        calls.append({"url": url, **kwargs})
        dest = out_dir / f"{kwargs['filename_stem']}.mp4"
        dest.write_bytes(b"pinterest-video")
        return dest

    monkeypatch.setattr(pinterest_source, "download_with_ytdlp", fake_download)

    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "2234567890123456789_slot00_example-video.mp4"
        source = PinterestSource()
        outcome = source.download_slot(video_pin, video_pin.slots[0], dest, DownloadOptions())
    assert outcome.method == "yt-dlp"
    assert outcome.path == dest
    assert calls[0]["referer"] == PINTEREST_REFERER


def test_ytdlp_options_only_add_pinterest_headers_when_given() -> None:
    generic = _ytdl_options(cookies_from_browser=None, retries=3, outtmpl="x.%(ext)s")
    assert generic["http_headers"] == {}
    pinterest = _ytdl_options(
        cookies_from_browser=None,
        retries=3,
        outtmpl="x.%(ext)s",
        referer=PINTEREST_REFERER,
    )
    assert pinterest["http_headers"]["Referer"] == "https://www.pinterest.com/"
    assert pinterest["http_headers"]["User-Agent"]
