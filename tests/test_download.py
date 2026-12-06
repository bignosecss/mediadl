from __future__ import annotations

import hashlib
from pathlib import Path

import httpx
import pytest

from mediadl import download as download_module
from mediadl.download import (
    _is_retryable_ytdlp,
    download_collection,
    download_direct,
    sha256_file,
)
from mediadl.models import DownloadError, MediaFile, NetworkBlockedError


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_download_direct_retries_403(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(403, text="blocked")
        return httpx.Response(
            200,
            content=b"fake-mp4-data",
            headers={"content-type": "video/mp4", "content-length": "13"},
        )

    dest = tmp_path / "video.mp4"
    download_direct(
        _client(handler),
        "https://v1.pinimg.com/video.mp4",
        dest,
        retries=3,
        backoff=0.5,
        sleep=sleeps.append,
    )
    assert dest.read_bytes() == b"fake-mp4-data"
    assert len(calls) == 2
    assert sleeps == [0.5]
    assert not dest.with_name("video.mp4.part").exists()


def test_download_direct_retries_html_block_page(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(
                200, text="<html>blocked</html>", headers={"content-type": "text/html"}
            )
        return httpx.Response(200, content=b"ok", headers={"content-type": "video/mp4"})

    dest = tmp_path / "video.mp4"
    download_direct(
        _client(handler), "https://v1.pinimg.com/video.mp4", dest, retries=3, sleep=lambda _: None
    )
    assert dest.read_bytes() == b"ok"
    assert len(calls) == 2


def test_download_direct_404_is_not_retried(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(404)

    with pytest.raises(DownloadError, match="404"):
        download_direct(
            _client(handler),
            "https://v1.pinimg.com/gone.mp4",
            tmp_path / "video.mp4",
            retries=4,
            sleep=lambda _: None,
        )
    assert len(calls) == 1


@pytest.mark.parametrize("status", [400, 401, 405])
def test_download_direct_permanent_4xx_is_not_retried(tmp_path: Path, status: int) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status)

    with pytest.raises(DownloadError, match=f"HTTP {status}"):
        download_direct(
            _client(handler),
            "https://v1.pinimg.com/video.mp4",
            tmp_path / "video.mp4",
            retries=4,
            sleep=lambda _: None,
        )
    assert len(calls) == 1


def test_download_direct_retries_connection_errors(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            raise httpx.ConnectError("connection reset", request=request)
        return httpx.Response(
            200,
            content=b"ok",
            headers={"content-type": "video/mp4", "content-length": "2"},
        )

    dest = tmp_path / "video.mp4"
    download_direct(
        _client(handler),
        "https://v1.pinimg.com/video.mp4",
        dest,
        retries=3,
        backoff=0.25,
        sleep=sleeps.append,
    )
    assert dest.read_bytes() == b"ok"
    assert len(calls) == 2
    assert sleeps == [0.25]


@pytest.mark.parametrize(
    "exc_type",
    [httpx.TooManyRedirects, httpx.DecodingError],
)
def test_download_direct_non_transport_request_error_is_permanent(
    tmp_path: Path, exc_type: type[httpx.RequestError]
) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        raise exc_type("broken response", request=request)

    with pytest.raises(DownloadError, match="request failed"):
        download_direct(
            _client(handler),
            "https://v1.pinimg.com/video.mp4",
            tmp_path / "video.mp4",
            retries=3,
            sleep=lambda _: None,
        )
    assert len(calls) == 1


def test_download_direct_persistent_403(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(403)

    with pytest.raises(NetworkBlockedError, match="after 3 attempts"):
        download_direct(
            _client(handler),
            "https://v1.pinimg.com/video.mp4",
            tmp_path / "video.mp4",
            retries=3,
            sleep=lambda _: None,
        )
    assert len(calls) == 3


def test_download_direct_detects_truncated_body(tmp_path: Path) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(
                200,
                content=b"short",
                headers={"content-type": "video/mp4", "content-length": "100"},
            )
        return httpx.Response(
            200,
            content=b"full-body",
            headers={"content-type": "video/mp4", "content-length": "9"},
        )

    dest = tmp_path / "video.mp4"
    download_direct(
        _client(handler), "https://v1.pinimg.com/video.mp4", dest, retries=3, sleep=lambda _: None
    )
    assert dest.read_bytes() == b"full-body"
    assert len(calls) == 2


def test_sha256_file(tmp_path: Path) -> None:
    path = tmp_path / "data.bin"
    path.write_bytes(b"abc")
    assert sha256_file(path) == hashlib.sha256(b"abc").hexdigest()


def test_board_none_entry_is_recorded_as_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    probe = {"title": "Example board", "id": "board-id", "entries": [{"id": "1"}]}
    downloaded = {"entries": [None]}

    def fake_run(url, options, *, download, **kwargs):
        return downloaded if download else probe

    monkeypatch.setattr(download_module, "_run_ytdlp", fake_run)
    result = download_collection(
        "https://www.pinterest.com/example-user/example-board/",
        tmp_path,
        fetched_at="2026-01-01T00:00:00Z",
    )
    assert result.files == []
    assert result.failures == [{"id": "unknown", "error": "yt-dlp did not produce an entry"}]


def test_board_with_no_files_and_no_failures_is_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = {"title": "Empty board", "id": "board-id", "entries": []}

    monkeypatch.setattr(download_module, "_run_ytdlp", lambda *args, **kwargs: empty)
    with pytest.raises(DownloadError, match="did not download anything"):
        download_collection(
            "https://www.pinterest.com/example-user/empty-board/",
            tmp_path,
            fetched_at="2026-01-01T00:00:00Z",
        )


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("SSL: UNEXPECTED_EOF_WHILE_READING", True),
        ("HTTP Error 403: Forbidden", True),
        ("HTTP Error 408: Request Timeout", True),
        ("HTTP Error 425: Too Early", True),
        ("HTTP Error 429: Too Many Requests", True),
        ("HTTP Error 500: Internal Server Error", True),
        ("HTTP Error 502: Bad Gateway", True),
        ("HTTP Error 503: Service Unavailable", True),
        ("HTTP Error 504: Gateway Timeout", True),
        ("Connection reset by peer", True),
        ("HTTP Error 404: Not Found", False),
        ("No video formats found!", False),
        ("Unsupported URL", False),
    ],
)
def test_is_retryable_ytdlp(reason: str, expected: bool) -> None:
    assert _is_retryable_ytdlp(reason) is expected


def test_download_media_forwards_referer_to_direct(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: dict[str, object] = {}

    def fake_download_direct(client, url, dest, **kwargs) -> None:
        calls.update(kwargs)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"video")

    monkeypatch.setattr(download_module, "download_direct", fake_download_direct)

    media = MediaFile(url="https://example.com/video.mp4", format_id="test")
    dest = tmp_path / "video.mp4"
    method, written = download_module.download_media(
        None, media, dest, referer="https://example.com/"
    )

    assert method == "direct"
    assert written == dest
    assert calls["referer"] == "https://example.com/"
