"""Turn Pinterest PinResource JSON into the package's data models."""

from __future__ import annotations

import re
import unicodedata
from typing import Any
from urllib.parse import urlparse

from .models import (
    MediaFile,
    MediaUnavailableError,
    Pin,
    PinKind,
    Slot,
    Uploader,
)

_PIN_PATH_RE = re.compile(r"/pin/(?:[^/?#]+--)?(\d+)(?:[/?#]|$)")
_PIN_ID_RE = re.compile(r"^\d+$")
_NUMBERED_ITEM_RE = re.compile(r"^\s*(\d{1,2})[.)]\s+(.+?)\s*$", re.MULTILINE)
_SLUG_RE = re.compile(r"[^a-z0-9]+")
_WINDOWS_ILLEGAL_RE = re.compile(r'[\x00-\x1f<>:"|?*]')
_WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

# Pinterest serves the same site from a country-code domain per market. Match
# the exact registrable domain or a subdomain of it; never a substring such as
# ``notpinterest.com``.
PINTEREST_DOMAINS = frozenset(
    {
        "pinterest.com",
        "pinterest.co.uk",
        "pinterest.ca",
        "pinterest.com.au",
        "pinterest.at",
        "pinterest.be",
        "pinterest.ch",
        "pinterest.cl",
        "pinterest.co",
        "pinterest.co.in",
        "pinterest.co.kr",
        "pinterest.co.nz",
        "pinterest.co.za",
        "pinterest.com.ar",
        "pinterest.com.br",
        "pinterest.com.co",
        "pinterest.com.hk",
        "pinterest.com.mx",
        "pinterest.com.my",
        "pinterest.com.pe",
        "pinterest.com.sg",
        "pinterest.com.tr",
        "pinterest.com.tw",
        "pinterest.com.ua",
        "pinterest.com.ve",
        "pinterest.cz",
        "pinterest.de",
        "pinterest.dk",
        "pinterest.es",
        "pinterest.fi",
        "pinterest.fr",
        "pinterest.gr",
        "pinterest.hu",
        "pinterest.ie",
        "pinterest.in",
        "pinterest.it",
        "pinterest.jp",
        "pinterest.co.jp",
        "pinterest.kr",
        "pinterest.mx",
        "pinterest.nl",
        "pinterest.no",
        "pinterest.nz",
        "pinterest.ph",
        "pinterest.pl",
        "pinterest.pt",
        "pinterest.ro",
        "pinterest.ru",
        "pinterest.se",
        "pinterest.sk",
        "pinterest.tr",
    }
)
PINIMG_DOMAINS = frozenset({"pinimg.com"})


def _ensure_scheme(url: str) -> str:
    if "://" not in url:
        return f"https://{url}"
    return url


def _host_matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith(f".{domain}")


def is_pinterest_domain(host: str) -> bool:
    """Return True for ``pinterest.com`` and its country-code domains."""
    normalized = host.strip().lower().lstrip(".")
    return any(_host_matches(normalized, domain) for domain in PINTEREST_DOMAINS)


def is_pinimg_domain(host: str) -> bool:
    """Return True for the exact Pinimg domain or one of its subdomains."""
    normalized = host.strip().lower().lstrip(".")
    return any(_host_matches(normalized, domain) for domain in PINIMG_DOMAINS)


def is_pinterest_host(url: str) -> bool:
    host = (urlparse(_ensure_scheme(url)).hostname or "").lower()
    return _host_matches(host, "pin.it") or is_pinterest_domain(host)


def is_pinimg_host(url: str) -> bool:
    host = (urlparse(_ensure_scheme(url)).hostname or "").lower()
    return is_pinimg_domain(host)


def pin_id_from_url(url: str) -> str | None:
    """Return the numeric pin id from a pin URL or a bare id."""
    value = url.strip()
    if _PIN_ID_RE.match(value):
        return value
    match = _PIN_PATH_RE.search(urlparse(_ensure_scheme(value)).path)
    return match.group(1) if match else None


def is_collection_url(url: str) -> bool:
    """Return True for ``/<user>/<board>/`` style Pinterest URLs."""
    value = _ensure_scheme(url.strip())
    parsed = urlparse(value)
    if not is_pinterest_host(value) or pin_id_from_url(value):
        return False
    segments = [part for part in parsed.path.split("/") if part]
    if len(segments) < 2:
        return False
    return segments[0].lower() not in {
        "pin",
        "ideas",
        "search",
        "resource",
        "login",
        "signup",
        "categories",
        "topics",
        "_",
    }


def canonical_pin_url(pin_id: str) -> str:
    return f"https://www.pinterest.com/pin/{pin_id}/"


def _text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value or None


def _as_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def parse_media_list(video_list: Any) -> list[MediaFile]:
    """Parse a Pinterest ``video_list`` mapping into media entries.

    ``V_HLSV4`` and ``V_HLSV3_MOBILE`` often point at the same playlist, so
    duplicate URLs are dropped while keeping the first (better) format id.
    """
    if not isinstance(video_list, dict):
        return []
    formats: list[MediaFile] = []
    seen: set[str] = set()
    for format_id, item in video_list.items():
        if not isinstance(item, dict):
            continue
        url = _text(item.get("url"))
        if not url or url in seen:
            continue
        seen.add(url)
        is_hls = "hls" in format_id.lower() or ".m3u8" in url.lower().split("?")[0]
        formats.append(
            MediaFile(
                url=url,
                format_id=format_id,
                width=_as_int(item.get("width")),
                height=_as_int(item.get("height")),
                duration_ms=_as_int(item.get("duration")),
                thumbnail=_text(item.get("thumbnail")),
                is_hls=is_hls,
            )
        )
    return formats


def _largest_image(images: Any) -> str | None:
    if not isinstance(images, dict):
        return None
    best_url: str | None = None
    best_pixels = -1
    for item in images.values():
        if not isinstance(item, dict):
            continue
        url = _text(item.get("url"))
        if not url:
            continue
        pixels = (_as_int(item.get("width")) or 0) * (_as_int(item.get("height")) or 0)
        if pixels > best_pixels:
            best_url, best_pixels = url, pixels
    return best_url


def _uploader(data: dict[str, Any]) -> Uploader:
    for key in ("closeup_attribution", "pinner", "origin_pinner"):
        source = data.get(key)
        if not isinstance(source, dict):
            continue
        name = _text(source.get("full_name")) or _text(source.get("first_name"))
        username = _text(source.get("username"))
        if name or username:
            return Uploader(
                name=name,
                username=username,
                uploader_id=str(source["id"]) if source.get("id") is not None else None,
            )
    return Uploader()


def _board(data: dict[str, Any]) -> tuple[str | None, str | None]:
    board = data.get("board") or data.get("pinned_to_board")
    if not isinstance(board, dict):
        return None, None
    name = _text(board.get("name"))
    url = _text(board.get("url"))
    if url and url.startswith("/"):
        owner = board.get("owner") if isinstance(board.get("owner"), dict) else {}
        username = _text(owner.get("username")) if owner else None
        if username and not url.startswith(f"/{username}/"):
            url = f"/{username}{url}"
        url = f"https://www.pinterest.com{url}"
    return name, url


def _resource_data(payload: Any) -> dict[str, Any]:
    if isinstance(payload, dict) and "resource_response" in payload:
        response = payload.get("resource_response")
        if not isinstance(response, dict):
            raise MediaUnavailableError("Pinterest returned an invalid response envelope.")
        status = response.get("status")
        error = response.get("error") if isinstance(response.get("error"), dict) else {}
        if (status and status != "success") or (error and not response.get("data")):
            message = _text(error.get("message")) or f"Pinterest returned {status or 'an error'}"
            raise MediaUnavailableError(message)
        payload = response.get("data")
    if not isinstance(payload, dict) or not payload:
        raise MediaUnavailableError("Pinterest returned no pin data.")
    return payload


def _carousel_slots(data: dict[str, Any]) -> list[Slot]:
    carousel = data.get("carousel_data")
    if not isinstance(carousel, dict):
        return []
    slots: list[Slot] = []
    for index, item in enumerate(carousel.get("carousel_slots") or []):
        if not isinstance(item, dict):
            continue
        videos = item.get("videos") if isinstance(item.get("videos"), dict) else {}
        formats = parse_media_list(videos.get("video_list"))
        image_url = _largest_image(item.get("images"))
        slots.append(
            Slot(
                index=index,
                kind="video" if formats else ("image" if image_url else "unknown"),
                formats=formats,
                title=_text(item.get("title")) or _text(item.get("grid_title")),
                description=_text(item.get("description")),
                link=_text(item.get("link")),
                image_url=image_url,
            )
        )
    return slots


def _story_slots(data: dict[str, Any]) -> list[Slot]:
    story = data.get("story_pin_data")
    if not isinstance(story, dict):
        return []
    slots: list[Slot] = []
    index = 0
    for page in story.get("pages") or []:
        if not isinstance(page, dict):
            continue
        blocks = [block for block in page.get("blocks") or [] if isinstance(block, dict)]
        page_text = next(
            (_text(block.get("text")) for block in blocks if _text(block.get("text"))),
            None,
        )
        for block in blocks:
            video = block.get("video")
            if not isinstance(video, dict):
                continue
            formats = parse_media_list(video.get("video_list"))
            if not formats:
                continue
            slots.append(Slot(index=index, kind="video", formats=formats, title=page_text))
            index += 1
    return slots


def parse_pin_response(
    payload: Any,
    *,
    source_url: str | None = None,
    pin_id: str | None = None,
) -> Pin:
    """Parse a PinResource response envelope (or its ``data`` object)."""
    data = _resource_data(payload)
    resolved_id = str(data.get("id") or pin_id or "")
    if not resolved_id:
        raise MediaUnavailableError("Pinterest returned a pin without an id.")

    board_name, board_url = _board(data)
    pin = Pin(
        pin_id=resolved_id,
        source_url=source_url or canonical_pin_url(resolved_id),
        kind=PinKind.IMAGE,
        title=(
            _text(data.get("title"))
            or _text(data.get("grid_title"))
            or _text(data.get("seo_title"))
        ),
        description=_text(data.get("description")) or _text(data.get("seo_description")),
        uploader=_uploader(data),
        domain=_text(data.get("domain")),
        created_at=_text(data.get("created_at")),
        link=_text(data.get("link")),
        board_name=board_name,
        board_url=board_url,
        raw=data,
    )

    carousel_slots = _carousel_slots(data)
    if carousel_slots:
        pin.kind = PinKind.CAROUSEL
        pin.slots = carousel_slots
        _assign_slugs(pin)
        return pin

    story_slots = _story_slots(data)
    if story_slots:
        pin.kind = PinKind.STORY
        pin.slots = story_slots
        _assign_slugs(pin)
        return pin

    videos = data.get("videos") if isinstance(data.get("videos"), dict) else {}
    formats = parse_media_list(videos.get("video_list"))
    if formats:
        pin.kind = PinKind.VIDEO
        pin.slots = [Slot(index=0, kind="video", formats=formats)]
        _assign_slugs(pin)
        return pin

    embed = data.get("embed") if isinstance(data.get("embed"), dict) else {}
    embed_url = _text(embed.get("src"))
    if embed_url:
        pin.kind = PinKind.EMBED
        pin.slots = [Slot(index=0, kind="embed", embed_url=embed_url)]
        _assign_slugs(pin)
        return pin

    image_url = _largest_image(data.get("images"))
    pin.kind = PinKind.IMAGE
    if image_url:
        pin.slots = [Slot(index=0, kind="image", image_url=image_url)]
    _assign_slugs(pin)
    return pin


def extract_numbered_items(description: str | None) -> list[str]:
    """Extract the names from a numbered list such as ``1. Example Window``."""
    if not description:
        return []
    return [match.group(2).strip() for match in _NUMBERED_ITEM_RE.finditer(description)]


def slugify(value: str | None, *, max_length: int = 80) -> str:
    if not value:
        return ""
    normalized = unicodedata.normalize("NFKD", value)
    ascii_value = normalized.encode("ascii", "ignore").decode("ascii").lower()
    ascii_value = ascii_value.replace("'", "").replace("’", "")
    slug = _SLUG_RE.sub("-", ascii_value).strip("-")
    return slug[:max_length].strip("-")


def safe_path_component(value: str | None) -> str:
    """Return *value* as a single path component that is safe on Windows.

    Normal IDs are preserved. Path separators and ``.`` / ``..`` are
    neutralized with :func:`slugify`. Other Windows-illegal characters and
    control characters become ``_``; trailing dots and spaces are removed; and
    reserved device names are prefixed with ``_``. This keeps an extractor from
    writing outside ``--out`` or creating an unusable Windows filename.
    """
    text = str(value or "")
    if "/" in text or "\\" in text or text in {".", ".."}:
        text = slugify(text)
    text = _WINDOWS_ILLEGAL_RE.sub("_", text)
    text = text.strip().rstrip(". ")
    if not text or text in {".", ".."}:
        return "unknown"
    stem = text.split(".", 1)[0].strip().upper()
    if stem in _WINDOWS_RESERVED_NAMES:
        text = f"_{text}"
    return text


def _assign_slugs(pin: Pin) -> None:
    video_slots = pin.video_slots
    if not video_slots:
        return

    names = extract_numbered_items(pin.description)
    if names:
        # Story/carousel pins often have a cover video before the numbered
        # items. Aligning from the end puts "4. Example Cursor" on slot 4
        # even when slot 0 is an unlisted intro.
        targets = video_slots[-len(names) :] if len(names) <= len(video_slots) else video_slots
        for slot, name in zip(targets, names, strict=False):
            slot.slug = slugify(name) or None

    for slot in video_slots:
        if slot.slug:
            continue
        if slot.title:
            slot.slug = slugify(slot.title) or None
        if not slot.slug and len(video_slots) == 1:
            slot.slug = slugify(pin.title) or None
        if not slot.slug:
            slot.slug = f"video{slot.index:02d}"


def build_filename(pin_id: str, slot_index: int, slug: str | None) -> str:
    safe_id = safe_path_component(pin_id)
    safe_slug = _SLUG_RE.sub("-", (slug or "").lower()).strip("-")[:80].strip("-")
    if not safe_slug:
        safe_slug = f"video{slot_index:02d}"
    return f"{safe_id}_slot{slot_index:02d}_{safe_slug}.mp4"
