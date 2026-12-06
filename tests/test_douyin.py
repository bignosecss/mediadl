from __future__ import annotations

import os
import time
from pathlib import Path

import httpx
import pytest

from mediadl.api import DEFAULT_USER_AGENT
from mediadl.models import DownloadError, MediaFile, NoVideoError, Pin, PinKind, Slot
from mediadl.sources import DouyinSource, DownloadOptions, FetchOptions, SlotDownload, resolve
from mediadl.sources import douyin as douyin_source
from mediadl.sources.base import SourceError, UnsupportedSourceError
from mediadl.sources.douyin import (
    DOUYIN_REFERER,
    aweme_id_from_url,
    canonical_douyin_url,
    embed_url_for,
    find_chrome,
    is_douyin_host,
    parse_embed_dom,
)

FIXTURES = Path(__file__).parent / "fixtures"
AWEME_ID = "7714774063885673593"
OTHER_ID = "7714957092079092409"
CANONICAL = f"https://www.douyin.com/video/{AWEME_ID}"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _pin(*, resolver: str = "chrome") -> Pin:
    media = MediaFile(
        url="https://example.douyinvod.com/video/asset/?mime_type=video_mp4",
        format_id="douyin-embed",
        duration_ms=34000,
    )
    pin = Pin(
        pin_id=AWEME_ID,
        source_url=CANONICAL,
        kind=PinKind.VIDEO,
        provider="douyin",
        extractor="DouyinEmbed",
        domain="douyin.com",
        title="Example Douyin clip for tests",
        description="Example Douyin clip for tests",
        slots=[
            Slot(
                index=0,
                kind="video",
                formats=[media],
                link=CANONICAL,
                slug="example-douyin-clip-for-tests",
            )
        ],
        raw={"_mediadl_resolver": resolver, "embed_url": embed_url_for(AWEME_ID)},
    )
    if resolver == "yt-dlp":
        pin.raw = {"_mediadl_resolver": "yt-dlp"}
    return pin


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (f"https://www.douyin.com/video/{AWEME_ID}", AWEME_ID),
        (f"https://www.douyin.com/note/{AWEME_ID}", AWEME_ID),
        (f"https://www.douyin.com/share/video/{AWEME_ID}", AWEME_ID),
        (f"https://www.douyin.com/user/example?modal_id={AWEME_ID}", AWEME_ID),
        (f"https://www.douyin.com/discover?vid={AWEME_ID}", AWEME_ID),
        (f"https://open.douyin.com/player/video?vid={AWEME_ID}&autoplay=1", AWEME_ID),
        (f"https://m.douyin.com/share/video/{AWEME_ID}", AWEME_ID),
        (AWEME_ID, AWEME_ID),
    ],
)
def test_extracts_aweme_id(value: str, expected: str) -> None:
    assert aweme_id_from_url(value) == expected


def test_modal_id_wins_over_vid() -> None:
    url = f"https://www.douyin.com/user/example?vid={OTHER_ID}&modal_id={AWEME_ID}"
    assert aweme_id_from_url(url) == AWEME_ID
    url = f"https://www.douyin.com/discover?vid={OTHER_ID}&modal_id={AWEME_ID}"
    assert aweme_id_from_url(url) == AWEME_ID


def test_accepts_older_eighteen_digit_ids() -> None:
    older = "123456789012345678"
    assert aweme_id_from_url(f"https://www.douyin.com/video/{older}") == older


def test_parse_embed_dom_requires_video_element() -> None:
    with pytest.raises(SourceError, match="no <video>"):
        parse_embed_dom("<html><body>no player</body></html>", AWEME_ID)


def test_parse_embed_dom_rejects_empty_source() -> None:
    with pytest.raises(SourceError, match="no source"):
        parse_embed_dom('<video src=""></video>', AWEME_ID)


def test_parse_embed_dom_rejects_blob_source() -> None:
    with pytest.raises(SourceError, match="non-MP4"):
        parse_embed_dom('<video src="blob:https://example/123"></video>', AWEME_ID)


def test_parse_embed_dom_rejects_non_mp4_video() -> None:
    with pytest.raises(SourceError, match="non-MP4"):
        parse_embed_dom(
            '<video src="//example.douyinvod.com/v?mime_type=video_flv"></video>',
            AWEME_ID,
        )


def test_parse_embed_dom_treats_audio_as_no_video() -> None:
    with pytest.raises(NoVideoError, match="image carousel"):
        parse_embed_dom(
            '<video src="//example.douyinvod.com/audio.mp3"></video>',
            AWEME_ID,
        )


def test_parse_embed_dom_uses_source_child() -> None:
    dom = '<video><source src="//example.douyinvod.com/v?mime_type=video_mp4"></video>'
    details = parse_embed_dom(dom, AWEME_ID)
    assert details.video_url == "https://example.douyinvod.com/v?mime_type=video_mp4"


def test_parse_embed_dom_accepts_mp4_suffix() -> None:
    details = parse_embed_dom('<video src="//example.douyinvod.com/video.mp4"></video>', AWEME_ID)
    assert details.video_url == "https://example.douyinvod.com/video.mp4"


def test_media_url_preserves_entity_like_query_keys() -> None:
    dom = '<video src="//cdn.example/v?mime_type=video_mp4&amp;notify=2&amp;copy=3"></video>'
    details = parse_embed_dom(dom, AWEME_ID)
    assert details.video_url == ("https://cdn.example/v?mime_type=video_mp4&notify=2&copy=3")


def test_decode_attr_is_single_pass() -> None:
    assert douyin_source._decode_attr("&amp;quot;") == "&quot;"
    assert douyin_source._decode_attr("&amp;#38;") == "&#38;"


def test_parser_handles_greater_than_in_attributes() -> None:
    dom = (
        '<div class="video-desc" title="a > b">Real description</div>'
        '<video data-x="a > b" src="//cdn.example/v?mime_type=video_mp4"></video>'
    )
    details = parse_embed_dom(dom, AWEME_ID)
    assert details.description == "Real description"
    assert details.video_url == "https://cdn.example/v?mime_type=video_mp4"


def test_parse_embed_dom_ignores_scripts_comments_and_data_attrs() -> None:
    dom = """
    <script>const decoy = '<div class="video-desc">DECOY</div>
      <video src="//evil.example/mp3"></video>';</script>
    <!-- <div class="nickname">GHOST</div> -->
    <div data-class="video-desc">DATA-DECOY</div>
    <video data-src="//evil.example/mp3"
           src="//real.douyinvod.com/v?mime_type=video_mp4"></video>
    <div class="video-desc">Real description</div>
    <div class="nickname">RealCreator</div>
    """
    details = parse_embed_dom(dom, AWEME_ID)
    assert details.video_url == "https://real.douyinvod.com/v?mime_type=video_mp4"
    assert details.description == "Real description"
    assert details.nickname == "RealCreator"


def test_duration_parsing() -> None:
    assert douyin_source._parse_duration_ms("00:34") == 34000
    assert douyin_source._parse_duration_ms("01:02:03") == 3723000
    assert douyin_source._parse_duration_ms("00:00") is None
    assert douyin_source._parse_duration_ms("bad") is None
    assert douyin_source._parse_duration_ms(None) is None


def test_absolute_media_url() -> None:
    assert douyin_source._absolute_media_url("//cdn.example/v") == "https://cdn.example/v"
    assert douyin_source._absolute_media_url("/v") == "https://open.douyin.com/v"
    assert douyin_source._absolute_media_url("https://cdn.example/v") == "https://cdn.example/v"


@pytest.mark.parametrize(
    "value",
    [
        f"https://www.douyin.com/video/{AWEME_ID}",
        f"https://open.douyin.com/player/video?vid={AWEME_ID}",
        "https://v.douyin.com/example/",
        f"https://www.iesdouyin.com/share/video/{AWEME_ID}",
        AWEME_ID,
    ],
)
def test_matches_douyin_inputs(value: str) -> None:
    assert DouyinSource().matches(value)


def test_matches_does_not_claim_other_hosts() -> None:
    assert not DouyinSource().matches("https://example.com/video/123")
    assert not is_douyin_host("https://notdouyin.com/video/123")


@pytest.mark.parametrize(
    "url",
    [
        f"https://www.douyin.com/video/{AWEME_ID}",
        "https://v.douyin.com/example/",
    ],
)
def test_resolve_routes_douyin_urls(url: str) -> None:
    assert isinstance(resolve(url), DouyinSource)


def test_canonical_and_embed_urls() -> None:
    assert canonical_douyin_url(AWEME_ID) == CANONICAL
    assert embed_url_for(AWEME_ID) == (
        f"https://open.douyin.com/player/video?vid={AWEME_ID}&autoplay=1"
    )


def test_find_chrome_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEDIADL_CHROME", "/opt/example/chrome")
    assert find_chrome() == "/opt/example/chrome"


def test_fetch_maps_embed_dom_to_pin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(douyin_source, "find_chrome", lambda: "/usr/bin/google-chrome")
    monkeypatch.setattr(
        douyin_source,
        "dump_embed_dom",
        lambda aweme_id, *, chrome=None: _fixture("douyin_embed.html"),
    )

    source = DouyinSource()
    pin = source.fetch(f"https://www.douyin.com/video/{AWEME_ID}", FetchOptions())

    assert pin.pin_id == AWEME_ID
    assert pin.kind is PinKind.VIDEO
    assert pin.provider == "douyin"
    assert pin.extractor == "DouyinEmbed"
    assert pin.domain == "douyin.com"
    assert pin.source_url == CANONICAL
    assert pin.title == "Example Douyin clip for tests"
    assert pin.description == "Example Douyin clip for tests"
    assert pin.uploader.name == "ExampleCreator"
    assert pin.raw == {
        "_mediadl_resolver": "chrome",
        "embed_url": embed_url_for(AWEME_ID),
    }

    assert len(pin.slots) == 1
    slot = pin.slots[0]
    assert slot.index == 0
    assert slot.kind == "video"
    assert slot.link == CANONICAL
    assert slot.slug == "example-douyin-clip-for-tests"
    assert slot.formats[0].url == (
        "https://example.douyinvod.com/video/tos/example/asset/?a=6383&mime_type=video_mp4&x=1234"
    )
    assert slot.formats[0].format_id == "douyin-embed"
    assert slot.formats[0].duration_ms == 34000
    assert slot.formats[0].duration_s == 34.0


def test_image_post_raises_no_video(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(douyin_source, "find_chrome", lambda: "/usr/bin/google-chrome")
    monkeypatch.setattr(
        douyin_source,
        "dump_embed_dom",
        lambda aweme_id, *, chrome=None: _fixture("douyin_embed_image.html"),
    )

    with pytest.raises(NoVideoError, match="image carousel"):
        DouyinSource().fetch(f"https://www.douyin.com/video/{AWEME_ID}", FetchOptions())


def test_url_without_id_falls_back_to_ytdlp(monkeypatch: pytest.MonkeyPatch) -> None:
    requested: list[str] = []

    def fake_fetch(self, url: str, options: FetchOptions) -> Pin:
        requested.append(url)
        return _pin(resolver="chrome")

    monkeypatch.setattr(douyin_source.YtDlpSource, "fetch", fake_fetch)

    pin = DouyinSource().fetch("https://www.douyin.com/user/MS4wLjABAAAA", FetchOptions())
    assert requested == ["https://www.douyin.com/user/MS4wLjABAAAA"]
    assert pin.raw["_mediadl_resolver"] == "yt-dlp"


def test_missing_chrome_falls_back_to_ytdlp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(douyin_source, "find_chrome", lambda: None)

    def fake_fetch(self, url: str, options: FetchOptions) -> Pin:
        assert url == CANONICAL
        pin = _pin(resolver="chrome")
        pin.provider = None
        pin.domain = None
        return pin

    monkeypatch.setattr(douyin_source.YtDlpSource, "fetch", fake_fetch)

    pin = DouyinSource().fetch(f"https://www.douyin.com/video/{AWEME_ID}", FetchOptions())
    assert pin.provider == "douyin"
    assert pin.domain == "douyin.com"
    assert pin.raw["_mediadl_resolver"] == "yt-dlp"


def test_missing_chrome_override_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEDIADL_CHROME", "/nonexistent/chrome")

    def fake_fetch(self, url: str, options: FetchOptions) -> Pin:
        return _pin(resolver="chrome")

    monkeypatch.setattr(douyin_source.YtDlpSource, "fetch", fake_fetch)

    pin = DouyinSource().fetch(f"https://www.douyin.com/video/{AWEME_ID}", FetchOptions())
    assert pin.raw["_mediadl_resolver"] == "yt-dlp"


def test_fallback_preserves_unsupported_source_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(self, url: str, options: FetchOptions) -> Pin:
        raise UnsupportedSourceError("unsupported")

    monkeypatch.setattr(douyin_source.YtDlpSource, "fetch", fail)

    with pytest.raises(UnsupportedSourceError, match="unsupported"):
        DouyinSource().fetch("https://www.douyin.com/user/MS4wLjABAAAA", FetchOptions())


def test_missing_video_element_falls_back_to_ytdlp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(douyin_source, "find_chrome", lambda: "/usr/bin/google-chrome")
    monkeypatch.setattr(
        douyin_source,
        "dump_embed_dom",
        lambda aweme_id, *, chrome=None: "<html><body>no player</body></html>",
    )

    def fake_fetch(self, url: str, options: FetchOptions) -> Pin:
        return _pin(resolver="chrome")

    monkeypatch.setattr(douyin_source.YtDlpSource, "fetch", fake_fetch)

    pin = DouyinSource().fetch(f"https://www.douyin.com/video/{AWEME_ID}", FetchOptions())
    assert pin.raw["_mediadl_resolver"] == "yt-dlp"


def test_embed_failure_falls_back_to_ytdlp(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(douyin_source, "find_chrome", lambda: "/usr/bin/google-chrome")

    def fail(aweme_id: str, *, chrome: str | None = None) -> str:
        raise SourceError("chrome crashed")

    monkeypatch.setattr(douyin_source, "dump_embed_dom", fail)

    def fake_fetch(self, url: str, options: FetchOptions) -> Pin:
        return _pin(resolver="chrome")

    monkeypatch.setattr(douyin_source.YtDlpSource, "fetch", fake_fetch)

    pin = DouyinSource().fetch(f"https://www.douyin.com/video/{AWEME_ID}", FetchOptions())
    assert pin.raw["_mediadl_resolver"] == "yt-dlp"


def test_fallback_failure_explains_chrome(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(douyin_source, "find_chrome", lambda: None)

    def fail(self, url: str, options: FetchOptions) -> Pin:
        raise DownloadError("blocked")

    monkeypatch.setattr(douyin_source.YtDlpSource, "fetch", fail)

    with pytest.raises(SourceError, match="Chrome"):
        DouyinSource().fetch(f"https://www.douyin.com/video/{AWEME_ID}", FetchOptions())


def test_download_uses_douyin_referer(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[tuple[str, dict]] = []

    def fake_download(client, url: str, dest: Path, **kwargs) -> None:
        calls.append((url, kwargs))
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"douyin-video")

    monkeypatch.setattr(douyin_source, "download_direct", fake_download)

    pin = _pin()
    dest = tmp_path / f"{AWEME_ID}_slot00_example-douyin-clip-for-tests.mp4"
    outcome = DouyinSource().download_slot(pin, pin.slots[0], dest, DownloadOptions(retries=3))

    assert dest.read_bytes() == b"douyin-video"
    assert outcome.method == "direct"
    assert outcome.path == dest
    assert outcome.media is pin.slots[0].formats[0]
    url, kwargs = calls[0]
    assert url == pin.slots[0].formats[0].url
    assert kwargs["referer"] == DOUYIN_REFERER
    assert kwargs["user_agent"] == DEFAULT_USER_AGENT
    assert kwargs["retries"] == 3


def test_download_delegates_to_ytdlp_when_resolver_is_ytdlp(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[str] = []

    def fake_download_slot(self, pin, slot, dest, options) -> SlotDownload:
        calls.append(slot.formats[0].url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"yt-dlp-video")
        return SlotDownload("yt-dlp", slot.formats[0], slot.formats[0].url, path=dest)

    monkeypatch.setattr(douyin_source.YtDlpSource, "download_slot", fake_download_slot)

    pin = _pin(resolver="yt-dlp")
    dest = tmp_path / f"{AWEME_ID}_slot00_example-douyin-clip-for-tests.mp4"
    outcome = DouyinSource().download_slot(pin, pin.slots[0], dest, DownloadOptions())

    assert calls == [pin.slots[0].formats[0].url]
    assert outcome.method == "yt-dlp"
    assert dest.read_bytes() == b"yt-dlp-video"


def test_short_link_is_resolved_before_fetch(monkeypatch: pytest.MonkeyPatch) -> None:
    requested: list[str] = []
    target = f"https://www.douyin.com/video/{AWEME_ID}"

    def fake_get(self, url: str, **kwargs):
        requested.append(url)
        return httpx.Response(200, request=httpx.Request("GET", target))

    monkeypatch.setattr(httpx.Client, "get", fake_get)
    monkeypatch.setattr(douyin_source, "find_chrome", lambda: "/usr/bin/google-chrome")
    monkeypatch.setattr(
        douyin_source,
        "dump_embed_dom",
        lambda aweme_id, *, chrome=None: _fixture("douyin_embed.html"),
    )

    pin = DouyinSource().fetch("https://v.douyin.com/example/", FetchOptions())
    assert requested == ["https://v.douyin.com/example/"]
    assert pin.pin_id == AWEME_ID


def test_find_chrome_expands_user(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEDIADL_CHROME", "~/bin/chrome")
    assert find_chrome() == os.path.expanduser("~/bin/chrome")


def test_short_link_retries_transient_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    target = f"https://www.douyin.com/video/{AWEME_ID}"
    calls: list[str] = []
    sleeps: list[float] = []
    retries_seen: list[tuple[int, int, str, float]] = []

    def fake_get(self, url: str, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            raise httpx.ConnectError("temporary")
        return httpx.Response(200, request=httpx.Request("GET", target))

    monkeypatch.setattr(httpx.Client, "get", fake_get)
    monkeypatch.setattr(douyin_source.time, "sleep", lambda delay: sleeps.append(delay))
    monkeypatch.setattr(douyin_source, "find_chrome", lambda: "/usr/bin/google-chrome")
    monkeypatch.setattr(
        douyin_source,
        "dump_embed_dom",
        lambda aweme_id, *, chrome=None: _fixture("douyin_embed.html"),
    )

    options = FetchOptions(
        retries=2,
        on_retry=lambda *args: retries_seen.append(args),
    )
    pin = DouyinSource().fetch("https://v.douyin.com/example/", options)
    assert pin.pin_id == AWEME_ID
    assert len(calls) == 2
    assert sleeps == [1.0]
    assert retries_seen == [(1, 2, "temporary", 1.0)]


def test_short_link_failure_falls_back_to_ytdlp(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_get(self, url: str, **kwargs):
        raise httpx.ConnectError("down")

    requested: list[str] = []

    def fake_fetch(self, url: str, options: FetchOptions) -> Pin:
        requested.append(url)
        return _pin(resolver="chrome")

    monkeypatch.setattr(httpx.Client, "get", fake_get)
    monkeypatch.setattr(douyin_source.time, "sleep", lambda delay: None)
    monkeypatch.setattr(douyin_source.YtDlpSource, "fetch", fake_fetch)

    pin = DouyinSource().fetch("v.douyin.com/example/", FetchOptions(retries=2))
    assert requested == ["https://v.douyin.com/example/"]
    assert pin.raw["_mediadl_resolver"] == "yt-dlp"


def test_note_fallback_uses_original_url(monkeypatch: pytest.MonkeyPatch) -> None:
    requested: list[str] = []

    def fake_fetch(self, url: str, options: FetchOptions) -> Pin:
        requested.append(url)
        return _pin(resolver="chrome")

    monkeypatch.setattr(douyin_source, "find_chrome", lambda: None)
    monkeypatch.setattr(douyin_source.YtDlpSource, "fetch", fake_fetch)

    note_url = f"https://www.douyin.com/note/{AWEME_ID}"
    DouyinSource().fetch(note_url, FetchOptions())
    assert requested == [note_url]


def test_note_fallback_retries_canonical_when_unsupported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested: list[str] = []
    note_url = f"https://www.douyin.com/note/{AWEME_ID}"

    def fake_fetch(self, url: str, options: FetchOptions) -> Pin:
        requested.append(url)
        if url == note_url:
            raise UnsupportedSourceError("unsupported note URL")
        return _pin(resolver="chrome")

    monkeypatch.setattr(douyin_source, "find_chrome", lambda: None)
    monkeypatch.setattr(douyin_source.YtDlpSource, "fetch", fake_fetch)

    DouyinSource().fetch(note_url, FetchOptions())
    assert requested == [note_url, CANONICAL]


def _stub_chrome(tmp_path: Path, body: str) -> Path:
    script = tmp_path / "fake-chrome"
    script.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    script.chmod(0o755)
    return script


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell stub")
def test_dump_embed_dom_passes_flags_and_cleans_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    args_file = tmp_path / "args.txt"
    fixture = FIXTURES / "douyin_embed.html"
    script = _stub_chrome(
        tmp_path,
        f"printf '%s\\n' \"$@\" > '{args_file}'\ncat '{fixture}'\n",
    )
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    monkeypatch.setattr(douyin_source.os, "geteuid", lambda: 0, raising=False)

    dom = douyin_source.dump_embed_dom(AWEME_ID, chrome=str(script))

    assert "video-desc" in dom
    args = args_file.read_text(encoding="utf-8").splitlines()
    assert "--headless=new" in args
    assert "--disable-dev-shm-usage" in args
    assert "--dump-dom" in args
    assert "--proxy-server=http://127.0.0.1:7890" in args
    assert "--no-sandbox" in args
    assert args[-1] == embed_url_for(AWEME_ID)
    profile = next(arg for arg in args if arg.startswith("--user-data-dir="))
    assert not Path(profile.split("=", 1)[1]).exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell stub")
def test_dump_embed_dom_includes_chrome_stderr(tmp_path: Path) -> None:
    script = _stub_chrome(tmp_path, "echo 'sandbox denied' >&2\nexit 3\n")
    with pytest.raises(SourceError, match="status 3") as excinfo:
        douyin_source.dump_embed_dom(AWEME_ID, chrome=str(script))
    assert "sandbox denied" in str(excinfo.value)


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell stub")
def test_dump_embed_dom_rejects_empty_output(tmp_path: Path) -> None:
    script = _stub_chrome(tmp_path, "exit 0\n")
    with pytest.raises(SourceError, match="empty DOM"):
        douyin_source.dump_embed_dom(AWEME_ID, chrome=str(script))


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell stub")
def test_dump_embed_dom_times_out(tmp_path: Path) -> None:
    script = _stub_chrome(tmp_path, "exec sleep 5\n")
    started = time.monotonic()
    with pytest.raises(SourceError, match="did not finish"):
        douyin_source.dump_embed_dom(AWEME_ID, chrome=str(script), timeout=0.2)
    assert time.monotonic() - started < 2.0


def test_dump_embed_dom_wraps_profile_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_chrome = tmp_path / "chrome"
    fake_chrome.write_text("", encoding="utf-8")

    def fail(**kwargs):
        raise OSError("no space")

    monkeypatch.setattr(douyin_source.tempfile, "mkdtemp", fail)
    with pytest.raises(SourceError, match="temporary Chrome profile"):
        douyin_source.dump_embed_dom(AWEME_ID, chrome=str(fake_chrome))
