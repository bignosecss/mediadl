"""Media downloads: direct URLs and yt-dlp fallbacks."""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from .api import DEFAULT_USER_AGENT, parse_browser_spec
from .models import (
    CollectionResult,
    DownloadedFile,
    DownloadError,
    MediaFile,
    NetworkBlockedError,
)
from .parse import safe_path_component, slugify

RETRYABLE_STATUS = {403, 408, 425, 429, 500, 502, 503, 504}
PINTEREST_REFERER = "https://www.pinterest.com/"
RetryCallback = Callable[[int, int, str, float], None]


class _RetryableDownload(Exception):
    pass


def sha256_file(path: Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _retry_wait(
    attempt: int,
    retries: int,
    reason: str,
    *,
    backoff: float,
    sleep: Callable[[float], None],
    on_retry: RetryCallback | None,
) -> None:
    delay = min(backoff * (2 ** (attempt - 1)), 30.0)
    if on_retry is not None:
        on_retry(attempt, retries, reason, delay)
    sleep(delay)


def download_direct(
    client: httpx.Client,
    url: str,
    dest: Path,
    *,
    referer: str = PINTEREST_REFERER,
    user_agent: str = DEFAULT_USER_AGENT,
    retries: int = 5,
    backoff: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    on_retry: RetryCallback | None = None,
) -> None:
    """Stream a media URL to *dest*, retrying transient failures."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(f"{dest.name}.part")
    last_reason = "no response"

    for attempt in range(1, retries + 1):
        written = 0
        expected: int | None = None
        try:
            with client.stream(
                "GET",
                url,
                headers={
                    "User-Agent": user_agent,
                    "Accept": "*/*",
                    "Referer": referer,
                },
                follow_redirects=True,
            ) as response:
                if response.status_code == 404:
                    raise DownloadError(
                        f"Media URL returned 404: {url}. The media may have been removed."
                    )
                if response.status_code in RETRYABLE_STATUS:
                    raise _RetryableDownload(f"HTTP {response.status_code}")
                if response.status_code < 200 or response.status_code >= 300:
                    # Any other non-2xx answer is permanent: retrying a 400,
                    # 401, or 405 only wastes attempts.
                    raise DownloadError(f"Media URL returned HTTP {response.status_code}: {url}")

                content_type = response.headers.get("content-type", "").lower()
                if "text/html" in content_type:
                    raise _RetryableDownload("The server returned an HTML block page")

                length = response.headers.get("content-length")
                if length and length.isdigit():
                    expected = int(length)
                elif response.status_code == 200 and not content_type.startswith("video/"):
                    # pinimg usually sends video/mp4; do not trust a zero-byte stream.
                    expected = None

                with part.open("wb") as handle:
                    for chunk in response.iter_bytes(64 * 1024):
                        if not chunk:
                            continue
                        handle.write(chunk)
                        written += len(chunk)

            if expected is not None and written != expected:
                raise _RetryableDownload(f"incomplete download ({written} of {expected} bytes)")
            if written == 0:
                raise _RetryableDownload("empty response")
            os.replace(part, dest)
            return
        except DownloadError:
            part.unlink(missing_ok=True)
            raise
        except (_RetryableDownload, httpx.TransportError) as exc:
            part.unlink(missing_ok=True)
            last_reason = str(exc) or exc.__class__.__name__
            if attempt < retries:
                _retry_wait(
                    attempt,
                    retries,
                    last_reason,
                    backoff=backoff,
                    sleep=sleep,
                    on_retry=on_retry,
                )
        except httpx.RequestError as exc:
            # Non-transport request errors (for example TooManyRedirects or
            # DecodingError) will not improve on another attempt.
            part.unlink(missing_ok=True)
            raise DownloadError(f"Media URL request failed for {url}: {exc}") from exc

    raise NetworkBlockedError(
        f"Could not download {url} after {retries} attempts. Last error: {last_reason}. "
        "The server may throttle some IPs; check the network and retry."
    )


def _format_selector() -> str:
    # Ordinary Pinterest pins expose a best-quality direct rendition that
    # yt-dlp ranks correctly with its documented default. A height cap is
    # misleading here (720x900 portrait is "720p", while 1080x1920 is also
    # labelled V_720P), so let yt-dlp pick the best available stream.
    return "bv*+ba/b"


def _ytdl_options(
    *,
    cookies_from_browser: str | None,
    retries: int,
    outtmpl: str,
    playlist: bool = False,
    allow_playlist: bool = False,
    referer: str | None = None,
) -> dict[str, Any]:
    headers: dict[str, str] = {}
    if referer:
        # The browser-compatible User-Agent is only needed on the Pinterest
        # path. Generic yt-dlp extractors should not be forced into a Chrome
        # identity.
        headers["Referer"] = referer
        headers["User-Agent"] = DEFAULT_USER_AGENT
    options: dict[str, Any] = {
        "format": _format_selector(),
        "outtmpl": outtmpl,
        "merge_output_format": "mp4",
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "retries": retries,
        "fragment_retries": retries,
        "socket_timeout": 30,
        "concurrent_fragment_downloads": 1,
        "restrictfilenames": True,
        "windowsfilenames": False,
        "http_headers": headers,
    }
    if playlist:
        options["ignoreerrors"] = True
    elif not allow_playlist:
        options["noplaylist"] = True
    if cookies_from_browser:
        browser, profile = parse_browser_spec(cookies_from_browser)
        options["cookiesfrombrowser"] = (browser, profile, None, None)
    return options


def _filepath_from_info(info: dict[str, Any]) -> Path | None:
    for download in info.get("requested_downloads") or []:
        if not isinstance(download, dict):
            continue
        filepath = download.get("filepath")
        if filepath and Path(filepath).exists():
            return Path(filepath)
    filepath = info.get("filepath") or info.get("_filename")
    if filepath and Path(filepath).exists():
        return Path(filepath)
    for entry in info.get("entries") or []:
        if isinstance(entry, dict):
            path = _filepath_from_info(entry)
            if path is not None:
                return path
    return None


def _clean_ytdlp_error(exc: BaseException) -> str:
    message = str(exc).strip().splitlines()
    for line in reversed(message):
        if line.strip():
            return line.replace("ERROR: ", "").strip()
    return exc.__class__.__name__


class _YtdlpLogger:
    """Keep yt-dlp's error text out of stdout and expose it to the retry loop."""

    def __init__(self) -> None:
        self.errors: list[str] = []

    def debug(self, message: str) -> None:
        pass

    def info(self, message: str) -> None:
        pass

    def warning(self, message: str) -> None:
        pass

    def error(self, message: str) -> None:
        self.errors.append(message)


def _is_retryable_ytdlp(reason: str) -> bool:
    text = reason.lower()
    if any(
        marker in text
        for marker in (
            "http error 404",
            "not found",
            "no video formats",
            "unsupported url",
            "private",
            "login required",
        )
    ):
        return False
    return any(
        marker in text
        for marker in (
            "ssl",
            "unexpected_eof",
            "connection reset",
            "connection aborted",
            "timed out",
            "timeout",
            "http error 403",
            "http error 408",
            "http error 425",
            "http error 429",
            "http error 500",
            "http error 502",
            "http error 503",
            "http error 504",
            "temporarily unavailable",
            "returned no information",
            "unable to download json metadata",
        )
    )


def _run_ytdlp(
    url: str,
    options: dict[str, Any],
    *,
    download: bool,
    action: str,
    retries: int,
    backoff: float,
    sleep: Callable[[float], None],
    on_retry: RetryCallback | None,
) -> dict[str, Any]:
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError as YtDlpDownloadError

    last_reason = "unknown yt-dlp error"
    for attempt in range(1, retries + 1):
        logger = _YtdlpLogger()
        try:
            with YoutubeDL({**options, "logger": logger}) as ydl:
                info = ydl.extract_info(url, download=download)
            if info is None:
                raise YtDlpDownloadError(
                    "yt-dlp returned no information; the request was probably blocked"
                )
            return info
        except YtDlpDownloadError as exc:
            reason = _clean_ytdlp_error(exc)
            if logger.errors:
                reason = logger.errors[-1].replace("ERROR: ", "").strip()
            last_reason = reason
            if attempt >= retries or not _is_retryable_ytdlp(reason):
                raise DownloadError(f"{action} failed for {url}: {reason}") from exc
            _retry_wait(
                attempt,
                retries,
                reason,
                backoff=backoff,
                sleep=sleep,
                on_retry=on_retry,
            )
    raise DownloadError(f"{action} failed for {url} after {retries} attempts: {last_reason}")


def extract_info(
    url: str,
    *,
    cookies_from_browser: str | None = None,
    retries: int = 5,
    backoff: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    on_retry: RetryCallback | None = None,
    referer: str | None = None,
) -> dict[str, Any]:
    """Read metadata for *url* through yt-dlp without downloading."""
    options = _ytdl_options(
        cookies_from_browser=cookies_from_browser,
        retries=retries,
        outtmpl="%(id)s.%(ext)s",
        allow_playlist=True,
        referer=referer,
    )
    info = _run_ytdlp(
        url,
        options,
        download=False,
        action="yt-dlp read",
        retries=retries,
        backoff=backoff,
        sleep=sleep,
        on_retry=on_retry,
    )
    if not isinstance(info, dict):
        raise DownloadError(f"yt-dlp returned no media information for {url}")
    return info


def download_with_ytdlp(
    url: str,
    out_dir: Path,
    *,
    cookies_from_browser: str | None = None,
    retries: int = 5,
    filename_stem: str | None = None,
    referer: str | None = None,
    playlist_items: int | None = None,
    backoff: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    on_retry: RetryCallback | None = None,
) -> Path:
    """Download one URL through yt-dlp's Python API and return the file path."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = filename_stem or "%(id)s"
    options = _ytdl_options(
        cookies_from_browser=cookies_from_browser,
        retries=retries,
        outtmpl=str(out_dir / f"{stem}.%(ext)s"),
        allow_playlist=playlist_items is not None,
        referer=referer,
    )
    if playlist_items is not None:
        options["playlist_items"] = str(playlist_items)
    info = _run_ytdlp(
        url,
        options,
        download=True,
        action="yt-dlp download",
        retries=retries,
        backoff=backoff,
        sleep=sleep,
        on_retry=on_retry,
    )
    if not isinstance(info, dict):
        raise DownloadError(f"yt-dlp returned no media information for {url}")

    path = _filepath_from_info(info)
    if path is None:
        # yt-dlp normally reports the path. Fall back to the newest media file
        # in the destination directory if an older version omits it.
        candidates = [
            item
            for item in out_dir.iterdir()
            if item.is_file() and item.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}
        ]
        if candidates:
            path = max(candidates, key=lambda item: item.stat().st_mtime)
    if path is None:
        raise DownloadError(f"yt-dlp finished but produced no file for {url}")
    return path


def download_media(
    client: httpx.Client,
    media: MediaFile,
    dest: Path,
    *,
    cookies_from_browser: str | None = None,
    retries: int = 5,
    referer: str | None = None,
    backoff: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    on_retry: RetryCallback | None = None,
) -> tuple[str, Path]:
    """Download one slot format. Returns ``(method, written_path)``.

    The written path keeps the container extension yt-dlp chose, so a WebM or
    Matroska stream is never renamed to ``.mp4``.
    """
    if media.is_hls:
        produced = download_with_ytdlp(
            media.url,
            dest.parent,
            cookies_from_browser=cookies_from_browser,
            retries=retries,
            filename_stem=dest.stem,
            referer=referer,
            backoff=backoff,
            sleep=sleep,
            on_retry=on_retry,
        )
        return "yt-dlp", produced
    download_direct(
        client,
        media.url,
        dest,
        referer=referer or PINTEREST_REFERER,
        retries=retries,
        backoff=backoff,
        sleep=sleep,
        on_retry=on_retry,
    )
    return "direct", dest


def download_collection(
    url: str,
    out_dir: Path,
    *,
    cookies_from_browser: str | None = None,
    retries: int = 5,
    referer: str | None = PINTEREST_REFERER,
    backoff: float = 1.0,
    sleep: Callable[[float], None] = time.sleep,
    on_retry: RetryCallback | None = None,
    fetched_at: str,
) -> CollectionResult:
    """Download a board with yt-dlp's PinterestCollection extractor."""
    probe_options = _ytdl_options(
        cookies_from_browser=cookies_from_browser,
        retries=retries,
        outtmpl=str(out_dir / "%(id)s.%(ext)s"),
        playlist=True,
        referer=referer,
    )
    probe_options["extract_flat"] = "in_playlist"
    probe = _run_ytdlp(
        url,
        probe_options,
        download=False,
        action="yt-dlp board read",
        retries=retries,
        backoff=backoff,
        sleep=sleep,
        on_retry=on_retry,
    )
    if not isinstance(probe, dict):
        raise DownloadError(f"yt-dlp returned no collection information for {url}")

    title = probe.get("title") or probe.get("id") or "collection"
    fallback_id = safe_path_component(str(probe.get("id") or "unknown"))
    collection_dir = out_dir / (slugify(str(title)) or f"collection-{fallback_id}")
    collection_dir.mkdir(parents=True, exist_ok=True)

    options = _ytdl_options(
        cookies_from_browser=cookies_from_browser,
        retries=retries,
        outtmpl=str(collection_dir / "%(id)s_%(title).80s.%(ext)s"),
        playlist=True,
        referer=referer,
    )
    info = _run_ytdlp(
        url,
        options,
        download=True,
        action="yt-dlp board download",
        retries=retries,
        backoff=backoff,
        sleep=sleep,
        on_retry=on_retry,
    )

    files: list[DownloadedFile] = []
    failures: list[dict[str, Any]] = []
    entries = info.get("entries") if isinstance(info, dict) else None
    for entry in entries or []:
        if not isinstance(entry, dict):
            # ``ignoreerrors=True`` lets yt-dlp yield ``None`` for an entry it
            # could not process. Record it instead of silently dropping it.
            failures.append({"id": "unknown", "error": "yt-dlp did not produce an entry"})
            continue
        entry_id = str(entry.get("id") or "unknown")
        path = _filepath_from_info(entry)
        if path is None:
            reason = entry.get("_error") or "yt-dlp did not produce a file"
            failures.append({"id": entry_id, "title": entry.get("title"), "error": str(reason)})
            continue
        stat = path.stat()
        files.append(
            DownloadedFile(
                slot=None,
                filename=path.name,
                path=path,
                size_bytes=stat.st_size,
                sha256=sha256_file(path),
                url=entry.get("webpage_url"),
                duration_s=entry.get("duration"),
                width=entry.get("width"),
                height=entry.get("height"),
                method="yt-dlp",
            )
        )

    expected = len(probe.get("entries") or [])
    if expected and not files and not failures:
        raise DownloadError(
            f"yt-dlp read {expected} entries from {url} but downloaded none of them; "
            "Pinterest may have blocked the media requests."
        )
    if not files and not failures:
        raise DownloadError(
            f"yt-dlp did not download anything from {url}. The board may be empty, "
            "private, or blocked."
        )

    return CollectionResult(
        source_url=url,
        title=str(title),
        collection_dir=collection_dir,
        files=files,
        failures=failures,
        manifest_path=None,
        fetched_at=fetched_at,
    )


def write_manifest(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)
