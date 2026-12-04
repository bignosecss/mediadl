from __future__ import annotations

import pytest

from mediadl.models import MediaFile, MediaUnavailableError, PinKind, Slot
from mediadl.parse import (
    build_filename,
    extract_numbered_items,
    is_collection_url,
    is_pinimg_host,
    is_pinterest_host,
    parse_media_list,
    parse_pin_response,
    pin_id_from_url,
    safe_path_component,
    slugify,
)

from .conftest import load_fixture

TEST_PIN_URL = "https://www.pinterest.com/pin/1234567890123456789/"


def test_carousel_slots_are_parsed(carousel_pin) -> None:
    assert carousel_pin.kind is PinKind.CAROUSEL
    assert carousel_pin.pin_id == "1234567890123456789"
    assert len(carousel_pin.slots) == 6
    assert len(carousel_pin.video_slots) == 5
    assert [slot.index for slot in carousel_pin.slots] == [0, 1, 2, 3, 4, 5]
    assert carousel_pin.slots[5].kind == "image"
    assert carousel_pin.slots[5].formats == []


def test_carousel_durations_and_dimensions(carousel_pin) -> None:
    expected = [6.0, 5.2, 2.84, 4.84, 3.24]
    assert [slot.formats[0].duration_s for slot in carousel_pin.video_slots] == expected
    for slot in carousel_pin.video_slots:
        assert slot.formats[0].width == 720
        assert slot.formats[0].height == 900
        assert slot.formats[0].format_id == "V_720P"
        assert slot.formats[0].is_hls is False


def test_carousel_slugs_follow_numbered_description(carousel_pin) -> None:
    assert carousel_pin.slots[0].slug == "video00"
    assert carousel_pin.slots[1].slug == "example-window"
    assert carousel_pin.slots[2].slug == "example-text"
    assert carousel_pin.slots[3].slug == "example-transition"
    assert carousel_pin.slots[4].slug == "example-cursor"
    assert (
        build_filename(carousel_pin.pin_id, 4, carousel_pin.slots[4].slug)
        == "1234567890123456789_slot04_example-cursor.mp4"
    )


def test_quality_picks_direct_format_at_or_below_cap(carousel_pin) -> None:
    slot = carousel_pin.slots[4]
    assert slot.pick_format(720).format_id == "V_720P"
    assert slot.pick_format(1080).format_id == "V_720P"
    # Everything is above 480; the smallest available rendition wins.
    assert slot.pick_format(480).format_id == "V_720P"
    assert slot.pick_format(480).is_hls is False


def test_quality_selects_among_hls_when_no_direct_format() -> None:
    slot = Slot(
        index=0,
        kind="video",
        formats=[
            MediaFile(
                url="https://example.com/low.m3u8",
                format_id="V_HLSV4",
                width=480,
                height=854,
                is_hls=True,
            ),
            MediaFile(
                url="https://example.com/high.m3u8",
                format_id="V_HLSV3_MOBILE",
                width=720,
                height=1280,
                is_hls=True,
            ),
        ],
    )
    assert slot.pick_format(720).format_id == "V_HLSV3_MOBILE"
    assert slot.pick_format(480).format_id == "V_HLSV4"
    # Nothing is at or below 320, so the smallest HLS rendition wins.
    assert slot.pick_format(320).format_id == "V_HLSV4"


def test_media_list_drops_duplicate_hls_urls(carousel_pin) -> None:
    formats = carousel_pin.slots[0].formats
    assert [item.format_id for item in formats] == ["V_720P", "V_HLSV4"]
    assert formats[1].is_hls is True


def test_video_pin(video_pin) -> None:
    assert video_pin.kind is PinKind.VIDEO
    assert video_pin.title == "Example Video"
    assert len(video_pin.video_slots) == 1
    media = video_pin.video_slots[0].formats[0]
    assert (media.width, media.height) == (1080, 1920)
    assert media.duration_s == 57.7
    assert video_pin.video_slots[0].slug == "example-video"


def test_story_pin(story_pin) -> None:
    assert story_pin.kind is PinKind.STORY
    assert len(story_pin.video_slots) == 1
    slot = story_pin.video_slots[0]
    assert slot.formats[0].format_id == "V_EXP7"
    assert slot.formats[0].duration_s == 14.9
    assert slot.slug == "example-story-text"


def test_story_image_pages_are_ignored() -> None:
    pin = parse_pin_response(load_fixture("story_multi_pin.json"))
    assert pin.kind is PinKind.STORY
    assert len(pin.slots) == 1
    assert pin.slots[0].index == 0
    assert pin.slots[0].kind == "video"
    assert pin.slots[0].slug == "example-video-page"


def test_embed_pin(embed_pin) -> None:
    assert embed_pin.kind is PinKind.EMBED
    assert embed_pin.slots[0].kind == "embed"
    assert embed_pin.slots[0].embed_url == "https://example.com/embed/video"
    assert embed_pin.slots[0].formats == []


def test_image_pin(image_pin) -> None:
    assert image_pin.kind is PinKind.IMAGE
    assert image_pin.video_slots == []
    assert image_pin.slots[0].kind == "image"
    assert image_pin.slots[0].image_url


def test_not_found_envelope() -> None:
    with pytest.raises(MediaUnavailableError, match="Pin not found"):
        parse_pin_response(load_fixture("not_found.json"))


def test_empty_data_envelope() -> None:
    with pytest.raises(MediaUnavailableError, match="no pin data"):
        parse_pin_response(load_fixture("empty_data.json"))


def test_parse_accepts_data_object_without_envelope(carousel_pin) -> None:
    data = load_fixture("carousel_pin.json")["resource_response"]["data"]
    parsed = parse_pin_response(data)
    assert parsed.pin_id == carousel_pin.pin_id
    assert len(parsed.video_slots) == 5


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.pinterest.com/pin/1234567890123456789/", "1234567890123456789"),
        ("https://pinterest.com/pin/1234567890123456789", "1234567890123456789"),
        (
            "https://www.pinterest.co.uk/pin/some-slug--1234567890123456789/?x=1",
            "1234567890123456789",
        ),
        ("1234567890123456789", "1234567890123456789"),
        ("https://pin.it/abc123", None),
        ("https://example.com/pin/1234567890123456789/", "1234567890123456789"),
    ],
)
def test_pin_id_from_url(url: str, expected: str | None) -> None:
    assert pin_id_from_url(url) == expected


def test_collection_urls() -> None:
    assert is_collection_url("https://www.pinterest.com/example-user/inspiration/")
    assert is_collection_url("https://www.pinterest.ca/example-user/example-board/")
    assert not is_collection_url("https://www.pinterest.com/pin/1234567890123456789/")
    assert not is_collection_url("https://www.pinterest.com/ideas/art/123/")
    assert not is_collection_url("https://example.com/user/board/")


@pytest.mark.parametrize(
    "url",
    [
        "https://www.pinterest.com/pin/1234567890123456789/",
        "https://pinterest.co.uk/pin/1234567890123456789/",
        "https://de.pinterest.com/pin/1234567890123456789/",
        "https://pin.it/abc123",
        "https://www.pin.it/abc123",
    ],
)
def test_pinterest_hosts(url: str) -> None:
    assert is_pinterest_host(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "https://notpinterest.com/pin/1234567890123456789/",
        "https://pinterest.evil.example/pin/1234567890123456789/",
        "https://example.com/",
    ],
)
def test_non_pinterest_hosts(url: str) -> None:
    assert is_pinterest_host(url) is False


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://i.pinimg.com/236x/a.jpg", True),
        ("https://pinimg.com/a.jpg", True),
        ("https://evilpinimg.com/a.jpg", False),
        ("https://pinimg.com.evil.example/a.jpg", False),
    ],
)
def test_pinimg_hosts(url: str, expected: bool) -> None:
    assert is_pinimg_host(url) is expected


def test_numbered_description_items() -> None:
    description = "Intro\n1. Example One\n2) Example Two\n\n3. Example Three\nhttps://example.com"
    assert extract_numbered_items(description) == [
        "Example One",
        "Example Two",
        "Example Three",
    ]


def test_slugify() -> None:
    assert slugify("Example Cursor") == "example-cursor"
    assert slugify("  Café / Déjà vu!  ") == "cafe-deja-vu"
    assert slugify("عربي") == ""
    assert slugify(None) == ""


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1234567890123456789", "1234567890123456789"),
        ("abc_def", "abc_def"),
        ("a.b", "a.b"),
        ("../evil", "evil"),
        ("a/b", "a-b"),
        ("..\\evil", "evil"),
        ("..", "unknown"),
        (".", "unknown"),
        ("", "unknown"),
        ("C:evil", "C_evil"),
        ("a:b", "a_b"),
        ("CON", "_CON"),
        ("con.txt", "_con.txt"),
        ("NUL", "_NUL"),
        ("PRN", "_PRN"),
        ("AUX", "_AUX"),
        ("COM1", "_COM1"),
        ("COM9", "_COM9"),
        ("LPT1", "_LPT1"),
        ("LPT9", "_LPT9"),
        ("a.", "a"),
        ("a ", "a"),
        (" a ", "a"),
        ("a<b>c", "a_b_c"),
        ("a|b", "a_b"),
        ("a\x01b", "a_b"),
    ],
)
def test_safe_path_component(value: str, expected: str) -> None:
    assert safe_path_component(value) == expected


def test_build_filename_neutralizes_path_separators() -> None:
    filename = build_filename("../../evil", 0, "../clip")
    assert "/" not in filename
    assert "\\" not in filename
    assert filename == "evil_slot00_clip.mp4"


def test_parse_media_list_skips_bad_entries() -> None:
    assert parse_media_list(None) == []
    assert parse_media_list({"V_720P": {"width": 720}, "X": "nope"}) == []
    parsed = parse_media_list(
        {
            "V_720P": {"url": "https://example.com/a.mp4", "width": 720, "height": 900},
            "V_HLSV4": {"url": "https://example.com/a.m3u8", "width": 720, "height": 900},
        }
    )
    assert [item.is_hls for item in parsed] == [False, True]
