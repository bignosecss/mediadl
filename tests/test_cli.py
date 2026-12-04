from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from mediadl import cli
from mediadl.api import PinterestAPI
from mediadl.models import (
    CollectionResult,
    DownloadedFile,
    DownloadError,
    NetworkBlockedError,
)
from mediadl.sources import pinterest as pinterest_source

from .conftest import load_fixture
from .test_parse import TEST_PIN_URL


@pytest.fixture
def fake_downloads(monkeypatch: pytest.MonkeyPatch):
    def fake_download_media(client, media, dest: Path, **kwargs) -> tuple[str, Path]:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"video:" + dest.name.encode())
        return "direct", dest

    monkeypatch.setattr(pinterest_source, "download_media", fake_download_media)
    return fake_download_media


@pytest.fixture
def fixed_pin(monkeypatch: pytest.MonkeyPatch):
    def install(fixture_name: str):
        from mediadl.parse import parse_pin_response

        parsed = parse_pin_response(load_fixture(fixture_name))
        monkeypatch.setattr(
            PinterestAPI,
            "fetch_pin",
            lambda self, pin_id, source_url=None: parsed,
        )
        return parsed

    return install


def test_carousel_downloads_all_slots(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    fake_downloads,
    fixed_pin,
) -> None:
    fixed_pin("carousel_pin.json")
    code = cli.main([TEST_PIN_URL, "--out", str(tmp_path), "--json"])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload["kind"] == "carousel"
    assert payload["pin_id"] == "1234567890123456789"
    assert len(payload["files"]) == 5
    assert payload["skipped"] == [{"slot": 5, "reason": "image-only"}]
    names = [item["filename"] for item in payload["files"]]
    assert names == [
        "1234567890123456789_slot00_video00.mp4",
        "1234567890123456789_slot01_example-window.mp4",
        "1234567890123456789_slot02_example-text.mp4",
        "1234567890123456789_slot03_example-transition.mp4",
        "1234567890123456789_slot04_example-cursor.mp4",
    ]
    assert payload["files"][4]["duration_s"] == 3.24
    assert payload["files"][4]["width"] == 720
    assert payload["files"][4]["height"] == 900
    assert payload["total_size_bytes"] == sum(item["size_bytes"] for item in payload["files"])
    for item in payload["files"]:
        assert len(item["sha256"]) == 64
        assert Path(item["path"]).exists()

    pin_dir = tmp_path / "1234567890123456789"
    assert (pin_dir / "manifest.json").exists()


def test_manifest_contents(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    fake_downloads,
    fixed_pin,
) -> None:
    fixed_pin("carousel_pin.json")
    assert cli.main([TEST_PIN_URL, "--out", str(tmp_path), "--json"]) == 0
    capsys.readouterr()
    manifest_path = tmp_path / "1234567890123456789" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    assert manifest["source_url"] == TEST_PIN_URL
    assert manifest["fetched_at"].endswith("Z")
    assert manifest["pin_id"] == "1234567890123456789"
    assert manifest["uploader"]["username"] == "example_user"
    assert len(manifest["files"]) == 5
    first = manifest["files"][0]
    assert first["path"] == first["filename"]
    expected = hashlib.sha256(b"video:" + first["filename"].encode()).hexdigest()
    assert first["sha256"] == expected
    assert "size_bytes" in first


def test_slot_filter_only_downloads_example_cursor(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    fake_downloads,
    fixed_pin,
) -> None:
    fixed_pin("carousel_pin.json")
    code = cli.main([TEST_PIN_URL, "--out", str(tmp_path), "--slot", "4", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert len(payload["files"]) == 1
    item = payload["files"][0]
    assert item["filename"] == "1234567890123456789_slot04_example-cursor.mp4"
    assert item["duration_s"] == 3.24
    assert item["width"] == 720
    assert item["height"] == 900
    assert len(list((tmp_path / payload["pin_id"]).glob("*.mp4"))) == 1


def test_no_manifest_flag(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    fake_downloads,
    fixed_pin,
) -> None:
    fixed_pin("carousel_pin.json")
    code = cli.main([TEST_PIN_URL, "--out", str(tmp_path), "--no-manifest", "--json"])
    assert code == 0
    assert not (tmp_path / "1234567890123456789" / "manifest.json").exists()


def test_slot_out_of_range(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    fixed_pin,
) -> None:
    fixed_pin("carousel_pin.json")
    code = cli.main([TEST_PIN_URL, "--out", str(tmp_path), "--slot", "9"])
    captured = capsys.readouterr()
    assert code == 2
    assert "does not exist" in captured.err
    assert "Traceback" not in captured.err


def test_image_only_slot_is_a_clear_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    fixed_pin,
) -> None:
    fixed_pin("carousel_pin.json")
    code = cli.main([TEST_PIN_URL, "--out", str(tmp_path), "--slot", "5"])
    captured = capsys.readouterr()
    assert code == 2
    assert "image-only" in captured.err
    assert "Traceback" not in captured.err


def test_image_pin_has_no_video(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    fixed_pin,
) -> None:
    fixed_pin("image_pin.json")
    code = cli.main(["https://www.pinterest.com/pin/5234567890123456789/", "--out", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 2
    assert "no downloadable video" in captured.err
    assert "Traceback" not in captured.err
    assert not (tmp_path / "5234567890123456789").exists()


def test_network_failure_is_readable(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(self, pin_id, source_url=None):
        raise NetworkBlockedError(
            "Could not read pin 1234567890123456789 after 5 attempts. "
            "Pinterest throttles TLS connections from some IPs."
        )

    monkeypatch.setattr(PinterestAPI, "fetch_pin", fail)
    code = cli.main([TEST_PIN_URL, "--out", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 2
    assert "error:" in captured.err
    assert "throttles TLS" in captured.err
    assert "Traceback" not in captured.err


def test_normal_video_uses_ytdlp(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    fixed_pin,
) -> None:
    fixed_pin("video_pin.json")
    calls: list[dict] = []

    def fake_ytdlp(url, out_dir: Path, **kwargs) -> Path:
        calls.append({"url": url, **kwargs})
        dest = out_dir / f"{kwargs['filename_stem']}.mp4"
        dest.write_bytes(b"yt-dlp-video")
        return dest

    monkeypatch.setattr(pinterest_source, "download_with_ytdlp", fake_ytdlp)
    code = cli.main(
        ["https://www.pinterest.com/pin/2234567890123456789/", "--out", str(tmp_path), "--json"]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["kind"] == "video"
    assert payload["files"][0]["method"] == "yt-dlp"
    assert payload["files"][0]["filename"] == "2234567890123456789_slot00_example-video.mp4"
    assert payload["files"][0]["duration_s"] == 57.7
    assert calls[0]["url"] == "https://www.pinterest.com/pin/2234567890123456789/"


def test_normal_video_falls_back_to_direct_media(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    fixed_pin,
) -> None:
    fixed_pin("video_pin.json")

    def broken_ytdlp(url, out_dir: Path, **kwargs) -> Path:
        raise DownloadError("No video formats found!")

    def fake_download_media(client, media, dest: Path, **kwargs) -> tuple[str, Path]:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"direct-video")
        return "direct", dest

    monkeypatch.setattr(pinterest_source, "download_with_ytdlp", broken_ytdlp)
    monkeypatch.setattr(pinterest_source, "download_media", fake_download_media)
    code = cli.main(
        ["https://www.pinterest.com/pin/2234567890123456789/", "--out", str(tmp_path), "--json"]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["files"][0]["method"] == "direct"


def test_board_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fake_collection(url, out_dir: Path, **kwargs) -> CollectionResult:
        board_dir = out_dir / "example-board"
        board_dir.mkdir(parents=True, exist_ok=True)
        path = board_dir / "123_Test.mp4"
        path.write_bytes(b"board-video")
        return CollectionResult(
            source_url=url,
            title="example board",
            collection_dir=board_dir,
            files=[
                DownloadedFile(
                    slot=None,
                    filename=path.name,
                    path=path,
                    size_bytes=path.stat().st_size,
                    sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                    method="yt-dlp",
                )
            ],
            failures=[],
            manifest_path=None,
            fetched_at=kwargs["fetched_at"],
        )

    monkeypatch.setattr(cli, "download_collection", fake_collection)
    code = cli.main(
        [
            "https://www.pinterest.ca/example-user/example-board/",
            "--out",
            str(tmp_path),
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["kind"] == "collection"
    assert payload["title"] == "example board"
    assert len(payload["files"]) == 1
    assert (tmp_path / "example-board" / "manifest.json").exists()


def test_x_url_routes_through_generic_source(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mediadl.models import MediaFile, Pin, PinKind, Slot
    from mediadl.sources import SlotDownload

    pin = Pin(
        pin_id="9876543210987654321",
        source_url="https://x.com/example_user/status/9876543210987654321",
        kind=PinKind.VIDEO,
        provider="twitter",
        extractor="twitter",
        title="Example post title",
        slots=[
            Slot(
                index=0,
                kind="video",
                formats=[MediaFile(url="https://x.com/example_user/status/1", format_id="best")],
                slug="example-post-title",
            )
        ],
    )

    class StubSource:
        name = "yt-dlp"

        def matches(self, url: str) -> bool:
            return True

        def is_collection(self, url: str) -> bool:
            return False

        def fetch(self, url: str, options) -> Pin:
            return pin

        def download_slot(self, pin: Pin, slot: Slot, dest: Path, options) -> SlotDownload:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"x-video")
            return SlotDownload("yt-dlp", slot.formats[0], pin.source_url)

        def close(self) -> None:
            return None

    monkeypatch.setattr(cli, "resolve", lambda url, **kwargs: StubSource())
    code = cli.main([pin.source_url, "--out", str(tmp_path), "--json"])
    captured = capsys.readouterr()
    payload = json.loads(captured.out)

    assert code == 0
    assert payload["provider"] == "twitter"
    assert payload["extractor"] == "twitter"
    assert payload["files"][0]["filename"] == "9876543210987654321_slot00_example-post-title.mp4"
    pin_dir = tmp_path / "9876543210987654321"
    assert (pin_dir / payload["files"][0]["filename"]).exists()
    manifest = json.loads((pin_dir / "manifest.json").read_text())
    assert manifest["source"] == {
        "provider": "twitter",
        "extractor": "twitter",
        "url": pin.source_url,
        "entries": 1,
    }
    assert "provider=twitter extractor=twitter entries=1" in captured.err


def test_story_image_pages_are_not_numbered_or_skipped(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    fake_downloads,
    fixed_pin,
) -> None:
    fixed_pin("story_multi_pin.json")
    code = cli.main(
        [
            "https://www.pinterest.com/pin/6234567890123456789/",
            "--out",
            str(tmp_path),
            "--json",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["kind"] == "story"
    assert [item["slot"] for item in payload["files"]] == [0]
    assert payload["skipped"] == []
    assert payload["files"][0]["filename"] == ("6234567890123456789_slot00_example-video-page.mp4")


def test_pin_id_cannot_escape_output_dir(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from mediadl.models import MediaFile, Pin, PinKind, Slot
    from mediadl.sources import SlotDownload

    pin = Pin(
        pin_id="../evil",
        source_url="https://example.com/video/1",
        kind=PinKind.VIDEO,
        slots=[
            Slot(
                index=0,
                kind="video",
                formats=[MediaFile(url="https://example.com/media/1.mp4", format_id="best")],
                slug="clip",
            )
        ],
    )

    class StubSource:
        name = "yt-dlp"

        def matches(self, url: str) -> bool:
            return True

        def is_collection(self, url: str) -> bool:
            return False

        def fetch(self, url: str, options) -> Pin:
            return pin

        def download_slot(self, pin: Pin, slot: Slot, dest: Path, options) -> SlotDownload:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"video")
            return SlotDownload("yt-dlp", slot.formats[0], pin.source_url)

        def close(self) -> None:
            return None

    monkeypatch.setattr(cli, "resolve", lambda url, **kwargs: StubSource())
    code = cli.main([pin.source_url, "--out", str(tmp_path), "--json"])
    payload = json.loads(capsys.readouterr().out)

    assert code == 0
    assert payload["files"][0]["filename"] == "evil_slot00_clip.mp4"
    assert (tmp_path / "evil" / "evil_slot00_clip.mp4").exists()
    assert not (tmp_path.parent / "evil").exists()


def test_unsupported_url_is_a_readable_error(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = cli.main(["not a url", "--out", str(tmp_path)])
    captured = capsys.readouterr()
    assert code == 2
    assert "Unsupported URL" in captured.err
    assert "Traceback" not in captured.err


def test_embed_pin_uses_ytdlp(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    fixed_pin,
) -> None:
    fixed_pin("embed_pin.json")
    urls: list[str] = []

    def fake_ytdlp(url, out_dir: Path, **kwargs) -> Path:
        urls.append(url)
        dest = out_dir / f"{kwargs['filename_stem']}.mp4"
        dest.write_bytes(b"embed-video")
        return dest

    monkeypatch.setattr(pinterest_source, "download_with_ytdlp", fake_ytdlp)
    code = cli.main(
        ["https://www.pinterest.com/pin/4234567890123456789/", "--out", str(tmp_path), "--json"]
    )
    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["kind"] == "embed"
    assert payload["files"][0]["method"] == "yt-dlp"
    assert urls == ["https://example.com/embed/video"]
