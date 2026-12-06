"""Douyin source: the official embed player rendered by headless Chrome.

Douyin's web detail API is protected by Argus (``_signature``/``uifid``) and
answers unsigned requests with 403. Instead of reimplementing those signatures,
this source asks Chrome to render Douyin's public embed player and reads the
playable MP4 URL out of the resulting DOM. When Chrome is unavailable the source
delegates metadata and downloads to yt-dlp.
"""

from __future__ import annotations

import contextlib
import html
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

from ..api import DEFAULT_USER_AGENT
from ..download import RETRYABLE_STATUS, download_direct, download_with_ytdlp
from ..models import MediaDLError, MediaFile, NoVideoError, Pin, PinKind, Slot, Uploader
from ..parse import slugify
from .base import (
    DownloadOptions,
    FetchOptions,
    RetryCallback,
    SlotDownload,
    SourceError,
    UnsupportedSourceError,
)
from .ytdlp import YtDlpSource

DOUYIN_DOMAINS = frozenset({"douyin.com", "iesdouyin.com"})
DOUYIN_REFERER = "https://open.douyin.com/"
EMBED_PLAYER_URL = "https://open.douyin.com/player/video?vid={aweme_id}&autoplay=1"
CANONICAL_URL = "https://www.douyin.com/video/{aweme_id}"
SHORT_HOST = "v.douyin.com"
CHROME_ENV_VAR = "MEDIADL_CHROME"

_AWEME_ID_RE = re.compile(r"^\d{18,20}$")
_VIDEO_PATH_RE = re.compile(r"/(?:share/)?(?:video|note)/(\d{18,20})(?:[/?#]|$)")
_QUERY_ID_KEYS = ("modal_id", "vid", "item_id", "aweme_id")

_CHROME_CANDIDATES = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "chrome",
    "microsoft-edge",
    "msedge",
    "brave-browser",
)
_MAC_CHROME_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
)
_WINDOWS_CHROME_PATHS = (
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
)

_ATTRS = r"""(?:[^>"']|"[^"]*"|'[^']*')*"""
_TAG_RE = re.compile(rf"<[a-zA-Z/]{_ATTRS}>")
_WHITESPACE_RE = re.compile(r"\s+")
_OPEN_TAG_RE = re.compile(
    rf"<(?P<tag>[a-zA-Z][a-zA-Z0-9]*)\b(?P<attrs>{_ATTRS})>",
    re.IGNORECASE,
)
_CLASS_ATTR_RE = re.compile(
    r"(?<![\w-])class\s*=\s*(?P<quote>[\"'])(?P<classes>[^\"']*)(?P=quote)",
    re.IGNORECASE,
)
_VIDEO_TAG_RE = re.compile(rf"<video\b{_ATTRS}>", re.IGNORECASE)
_SOURCE_TAG_RE = re.compile(rf"<source\b{_ATTRS}>", re.IGNORECASE)
_SRC_ATTR_RE = re.compile(r"(?<![\w-])src\s*=\s*([\"'])(?P<src>.*?)\1", re.DOTALL | re.IGNORECASE)
_NOISE_RE = re.compile(
    rf"<(script|style)\b{_ATTRS}>.*?</\1\s*>|<!--.*?-->",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class EmbedDetails:
    """What the rendered Douyin embed player exposes in its DOM."""

    video_url: str
    description: str | None
    video_title: str | None
    nickname: str | None
    duration_ms: int | None


def _ensure_scheme(url: str) -> str:
    if "://" not in url:
        return f"https://{url}"
    return url


def is_douyin_host(url: str) -> bool:
    """Return True for ``douyin.com``, ``iesdouyin.com``, and their subdomains."""
    host = (urlparse(_ensure_scheme(url.strip())).hostname or "").lower()
    return any(host == domain or host.endswith(f".{domain}") for domain in DOUYIN_DOMAINS)


def aweme_id_from_url(url: str) -> str | None:
    """Return the numeric aweme id from a Douyin URL, or a bare id."""
    value = url.strip()
    if _AWEME_ID_RE.fullmatch(value):
        return value

    parsed = urlparse(_ensure_scheme(value))
    match = _VIDEO_PATH_RE.search(parsed.path)
    if match:
        return match.group(1)

    query = parse_qs(parsed.query)
    for key in _QUERY_ID_KEYS:
        for candidate in query.get(key, []):
            if _AWEME_ID_RE.fullmatch(candidate):
                return candidate
    return None


def canonical_douyin_url(aweme_id: str) -> str:
    return CANONICAL_URL.format(aweme_id=aweme_id)


def embed_url_for(aweme_id: str) -> str:
    return EMBED_PLAYER_URL.format(aweme_id=aweme_id)


def _is_chrome_path(value: str) -> bool:
    path = Path(value).expanduser()
    return path.is_file()


def find_chrome() -> str | None:
    """Return a Chrome/Chromium-compatible binary, or None when none is found."""
    override = os.environ.get(CHROME_ENV_VAR, "").strip()
    if override:
        return os.path.expanduser(override)

    for name in _CHROME_CANDIDATES:
        found = shutil.which(name)
        if found:
            return found

    if sys.platform == "darwin":
        for candidate in _MAC_CHROME_PATHS:
            if _is_chrome_path(candidate):
                return candidate

    if sys.platform == "win32":
        for template in _WINDOWS_CHROME_PATHS:
            candidate = os.path.expandvars(template)
            if _is_chrome_path(candidate):
                return candidate

    return None


def dump_embed_dom(
    aweme_id: str,
    *,
    chrome: str | None = None,
    timeout: float = 60.0,
) -> str:
    """Render the Douyin embed player in headless Chrome and return its DOM."""
    binary = chrome or find_chrome()
    if binary is None:
        raise SourceError(
            "Chrome/Chromium is required to render the Douyin embed player. "
            "Install Chrome or Chromium, or set MEDIADL_CHROME to its path."
        )
    if not Path(binary).expanduser().is_file() and shutil.which(binary) is None:
        raise SourceError(
            f"Chrome binary not found: {binary}. Install Chrome/Chromium or fix MEDIADL_CHROME."
        )

    try:
        profile = tempfile.mkdtemp(prefix="mediadl-douyin-")
    except OSError as exc:
        raise SourceError(f"Could not create a temporary Chrome profile: {exc}") from exc

    command = [
        binary,
        "--headless=new",
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--no-first-run",
        "--no-default-browser-check",
        f"--user-data-dir={profile}",
        "--window-size=1280,900",
        "--virtual-time-budget=20000",
        "--autoplay-policy=no-user-gesture-required",
        "--dump-dom",
    ]

    proxy = (
        os.environ.get("HTTPS_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("HTTP_PROXY")
        or os.environ.get("http_proxy")
    )
    if proxy:
        command.append(f"--proxy-server={proxy}")
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        command.append("--no-sandbox")
    command.append(embed_url_for(aweme_id))

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    popen_kwargs: dict[str, bool] = {}
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True
    process = None
    try:
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creationflags,
                **popen_kwargs,
            )
        except OSError as exc:
            raise SourceError(f"Could not run Chrome ({binary}): {exc}") from exc

        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            if os.name == "posix":
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.communicate(timeout=5)
            raise SourceError(
                f"Douyin's embed player did not finish rendering within {timeout:g} seconds."
            ) from exc
    finally:
        if process is not None and process.poll() is None:
            if os.name == "posix":
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=5)
        shutil.rmtree(profile, ignore_errors=True)

    if process.returncode != 0:
        stderr_lines = (stderr or "").strip().splitlines()
        detail = f" Last error: {stderr_lines[-1][:300]}" if stderr_lines else ""
        raise SourceError(
            f"Chrome exited with status {process.returncode} while rendering the Douyin embed."
            f"{detail}"
        )
    dom = stdout or ""
    if not dom.strip():
        raise SourceError("Chrome returned an empty DOM for the Douyin embed player.")
    return dom


def _clean_text(value: str) -> str | None:
    text = _TAG_RE.sub(" ", value)
    text = html.unescape(text)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    return text or None


def _matching_close(dom: str, tag: str, start: int) -> int | None:
    """Return the offset of the closing *tag* that matches the opening tag."""
    pattern = re.compile(
        rf"<(?P<close>/)?{re.escape(tag)}\b{_ATTRS}>",
        re.IGNORECASE,
    )
    depth = 1
    for match in pattern.finditer(dom, start):
        if match.group("close"):
            depth -= 1
            if depth == 0:
                return match.start()
        elif not match.group(0).endswith("/>"):
            depth += 1
    return None


def _element_text(dom: str, class_name: str) -> str | None:
    """Return the text of the first element whose class list contains *class_name*.

    Each opening tag is considered independently so an unrelated wrapper
    element cannot swallow a nested target (Douyin nests the title, nickname,
    and duration inside several containers).
    """
    for match in _OPEN_TAG_RE.finditer(dom):
        class_match = _CLASS_ATTR_RE.search(match.group("attrs"))
        if class_match is None or class_name not in class_match.group("classes").split():
            continue
        close = _matching_close(dom, match.group("tag"), match.end())
        if close is None:
            continue
        text = _clean_text(dom[match.end() : close])
        if text:
            return text
    return None


_ATTR_ENTITY_RE = re.compile(r"&(amp|#38|#x26|quot|#39);", re.IGNORECASE)
_ATTR_ENTITY_MAP = {"amp": "&", "#38": "&", "#x26": "&", "quot": '"', "#39": "'"}


def _decode_attr(value: str) -> str:
    """Decode the entities Chrome writes into an attribute value.

    ``html.unescape`` would also rewrite query keys such as ``&notify`` as
    ``¬ify``; only the serializer's escapes are relevant for a URL attribute.
    Substitution is single-pass so ``&amp;quot;`` stays ``&quot;``.
    """
    return _ATTR_ENTITY_RE.sub(lambda match: _ATTR_ENTITY_MAP[match.group(1).lower()], value)


def _tag_src(tag: str) -> str | None:
    match = _SRC_ATTR_RE.search(tag)
    if match is None:
        return None
    value = _decode_attr(match.group("src")).strip()
    return value or None


def _video_sources(dom: str) -> list[str]:
    """Return every non-empty video/source URL in document order."""
    sources: list[str] = []
    for tag in _VIDEO_TAG_RE.finditer(dom):
        src = _tag_src(tag.group(0))
        if src:
            sources.append(src)
            continue
        close = _matching_close(dom, "video", tag.end())
        segment = dom[tag.end() : close] if close is not None else ""
        for child in _SOURCE_TAG_RE.finditer(segment):
            child_src = _tag_src(child.group(0))
            if child_src:
                sources.append(child_src)
    return sources


def _absolute_media_url(src: str) -> str:
    if src.startswith("//"):
        return f"https:{src}"
    if src.startswith("/"):
        return f"{DOUYIN_REFERER.rstrip('/')}{src}"
    return src


def _parse_duration_ms(value: str | None) -> int | None:
    if not value:
        return None
    parts = value.strip().split(":")
    try:
        numbers = [int(part) for part in parts]
    except ValueError:
        return None
    if len(numbers) == 2:
        seconds = numbers[0] * 60 + numbers[1]
    elif len(numbers) == 3:
        seconds = numbers[0] * 3600 + numbers[1] * 60 + numbers[2]
    else:
        return None
    if seconds <= 0:
        return None
    return seconds * 1000


def _no_video_message(aweme_id: str) -> str:
    return (
        f"Douyin returned no playable MP4 for {aweme_id}. "
        "The post is probably an image carousel or uses an unsupported player."
    )


def _is_mp4_source(src: str) -> bool:
    lowered = src.lower()
    if "mime_type=video_mp4" in lowered:
        return True
    path = lowered.split("?", 1)[0].split("#", 1)[0]
    return path.endswith(".mp4")


def parse_embed_dom(dom: str, aweme_id: str) -> EmbedDetails:
    """Read the video URL and metadata out of a rendered embed player DOM."""
    dom = _NOISE_RE.sub("", dom)
    sources = _video_sources(dom)
    if not sources:
        if _VIDEO_TAG_RE.search(dom) is None:
            raise SourceError(
                f"Douyin embed player returned no <video> element for {aweme_id}; "
                "the page may not have finished rendering."
            )
        raise SourceError(
            f"Douyin embed player returned a <video> element with no source for {aweme_id}; "
            "the page may not have finished rendering."
        )

    mp4 = next((src for src in sources if _is_mp4_source(src)), None)
    if mp4 is None:
        if any(".mp3" in src.lower() or "mime_type=audio" in src.lower() for src in sources):
            raise NoVideoError(_no_video_message(aweme_id))
        raise SourceError(
            f"Douyin embed player exposed a non-MP4 source for {aweme_id}; "
            "falling back to yt-dlp may help."
        )

    return EmbedDetails(
        video_url=_absolute_media_url(mp4),
        description=_element_text(dom, "video-desc"),
        video_title=_element_text(dom, "video-title"),
        nickname=_element_text(dom, "nickname"),
        duration_ms=_parse_duration_ms(_element_text(dom, "time-duration")),
    )


def _strip_handle(value: str | None) -> str | None:
    if not value:
        return None
    return value.lstrip("@").strip() or None


class DouyinSource:
    """Douyin videos through the official embed player, with a yt-dlp fallback."""

    name = "douyin"

    def __init__(self) -> None:
        self._http: httpx.Client | None = None

    @property
    def _client(self) -> httpx.Client:
        if self._http is None:
            self._http = httpx.Client(
                headers={"User-Agent": DEFAULT_USER_AGENT},
                follow_redirects=True,
                timeout=30.0,
            )
        return self._http

    def matches(self, url: str) -> bool:
        value = url.strip()
        return bool(_AWEME_ID_RE.fullmatch(value)) or is_douyin_host(value)

    def is_collection(self, url: str) -> bool:
        return False

    def fetch(self, url: str, options: FetchOptions) -> Pin:
        try:
            resolved = self._resolve_url(url, options)
        except SourceError as exc:
            options.say(f"Could not resolve the Douyin URL ({exc}); trying yt-dlp.")
            return self._fetch_with_ytdlp(_ensure_scheme(url.strip()), options)

        aweme_id = aweme_id_from_url(resolved)
        if aweme_id is None:
            options.say("No single Douyin video id found; trying yt-dlp with the original URL.")
            return self._fetch_with_ytdlp(_ensure_scheme(url.strip()), options)

        canonical = canonical_douyin_url(aweme_id)
        fallback_url = resolved if resolved.startswith(("http://", "https://")) else canonical
        chrome = find_chrome()
        if chrome is None:
            options.say("Chrome/Chromium not found; falling back to yt-dlp for Douyin.")
            return self._fetch_with_ytdlp(fallback_url, options, canonical=canonical)

        # NoVideoError is intentionally not caught: an audio/image post should
        # not trigger a yt-dlp retry.
        try:
            dom = dump_embed_dom(aweme_id, chrome=chrome)
            details = parse_embed_dom(dom, aweme_id)
        except SourceError as exc:
            options.say(f"Douyin embed player failed ({exc}); falling back to yt-dlp.")
            return self._fetch_with_ytdlp(fallback_url, options, canonical=canonical)

        return self._to_pin(aweme_id, canonical, details)

    def _resolve_url(self, url: str, options: FetchOptions) -> str:
        value = url.strip()
        parsed = urlparse(_ensure_scheme(value))
        host = (parsed.hostname or "").lower()
        if host == SHORT_HOST or host.endswith(f".{SHORT_HOST}"):
            options.say(f"Resolving Douyin short link {value}…")
            return self._resolve_short_url(
                _ensure_scheme(value),
                retries=options.retries,
                on_retry=options.on_retry,
            )
        return value

    def _resolve_short_url(
        self,
        url: str,
        *,
        retries: int,
        on_retry: RetryCallback | None = None,
    ) -> str:
        last_reason = "no response"
        for attempt in range(1, retries + 1):
            try:
                response = self._client.get(url)
            except httpx.TransportError as exc:
                last_reason = str(exc) or exc.__class__.__name__
            except httpx.HTTPError as exc:
                raise SourceError(f"Could not resolve Douyin short link {url}: {exc}") from exc
            else:
                if response.status_code in RETRYABLE_STATUS:
                    last_reason = f"HTTP {response.status_code}"
                elif response.status_code >= 400:
                    raise SourceError(
                        f"Douyin short link {url} returned HTTP {response.status_code}."
                    )
                else:
                    return str(response.url)
            if attempt < retries:
                delay = min(1.0 * (2 ** (attempt - 1)), 30.0)
                if on_retry is not None:
                    on_retry(attempt, retries, last_reason, delay)
                time.sleep(delay)
        raise SourceError(
            f"Could not resolve Douyin short link {url} after {retries} attempts: {last_reason}"
        )

    def _fetch_with_ytdlp(
        self,
        url: str,
        options: FetchOptions,
        *,
        canonical: str | None = None,
    ) -> Pin:
        try:
            pin = YtDlpSource().fetch(url, options)
        except UnsupportedSourceError:
            if canonical is not None and canonical != url:
                return self._fetch_with_ytdlp(canonical, options)
            raise
        except MediaDLError as exc:
            raise SourceError(
                f"Could not read {url} through the Douyin embed player or yt-dlp. "
                "If Chrome/Chromium is not installed, install it (or set MEDIADL_CHROME) "
                "so the embed player can be rendered. If it is installed, the post may be "
                "an image carousel, deleted, private, or otherwise unsupported. You can "
                "also open douyin.com in a browser and pass --cookies-from-browser. "
                f"Original error: {exc}"
            ) from exc
        pin.provider = "douyin"
        pin.domain = pin.domain or "douyin.com"
        pin.raw["_mediadl_resolver"] = "yt-dlp"
        return pin

    def _to_pin(self, aweme_id: str, canonical: str, details: EmbedDetails) -> Pin:
        description = details.description
        title = description or f"Douyin video {aweme_id}"
        uploader_name = details.nickname or _strip_handle(details.video_title)
        return Pin(
            pin_id=aweme_id,
            source_url=canonical,
            kind=PinKind.VIDEO,
            provider="douyin",
            extractor="DouyinEmbed",
            domain="douyin.com",
            title=title,
            description=description,
            uploader=Uploader(name=uploader_name),
            slots=[
                Slot(
                    index=0,
                    kind="video",
                    formats=[
                        MediaFile(
                            url=details.video_url,
                            format_id="douyin-embed",
                            duration_ms=details.duration_ms,
                        )
                    ],
                    link=canonical,
                    slug=slugify(description) or None,
                )
            ],
            raw={"_mediadl_resolver": "chrome", "embed_url": embed_url_for(aweme_id)},
        )

    def download_slot(
        self,
        pin: Pin,
        slot: Slot,
        dest: Path,
        options: DownloadOptions,
    ) -> SlotDownload:
        if pin.raw.get("_mediadl_resolver") == "yt-dlp":
            return YtDlpSource().download_slot(pin, slot, dest, options)
        if slot.kind != "video":
            raise SourceError(f"Slot {slot.index} on pin {pin.pin_id} has no video.")

        media = slot.pick_format(options.quality)
        if media is None:
            raise SourceError(f"Slot {slot.index} on pin {pin.pin_id} has no downloadable format.")

        if media.is_hls:
            # Defensive: parse_embed_dom currently accepts only MP4, but keep this
            # path for a future player that exposes an m3u8 source.
            options.say(f"Downloading HLS stream with yt-dlp → {dest.name}…")
            path = download_with_ytdlp(
                media.url,
                dest.parent,
                cookies_from_browser=options.cookies_from_browser,
                retries=options.retries,
                filename_stem=dest.stem,
                referer=DOUYIN_REFERER,
                on_retry=options.on_retry,
            )
            return SlotDownload("yt-dlp", media, media.url, path=path)

        options.say(f"Downloading Douyin video → {dest.name}…")
        download_direct(
            self._client,
            media.url,
            dest,
            referer=DOUYIN_REFERER,
            user_agent=DEFAULT_USER_AGENT,
            retries=options.retries,
            on_retry=options.on_retry,
        )
        return SlotDownload("direct", media, media.url, path=dest)

    def close(self) -> None:
        if self._http is not None:
            self._http.close()
            self._http = None
