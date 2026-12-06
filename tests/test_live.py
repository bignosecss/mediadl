"""Opt-in tests that touch pinterest.com, pinimg.com, x.com, and douyin.com.

Run with ``uv run pytest -m live``. Set ``MEDIADL_LIVE_PIN``,
``MEDIADL_LIVE_X_URL``, and ``MEDIADL_LIVE_DOUYIN_URL`` to targets you are
allowed to fetch; each test is skipped when its variable is unset, and the
Douyin test also skips when Chrome/Chromium is not installed. CI never runs
these.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from mediadl.api import PinterestAPI
from mediadl.download import download_direct, sha256_file
from mediadl.models import PinKind
from mediadl.parse import pin_id_from_url
from mediadl.sources import FetchOptions, resolve
from mediadl.sources.douyin import find_chrome

LIVE_PIN_ENV = "MEDIADL_LIVE_PIN"
LIVE_X_ENV = "MEDIADL_LIVE_X_URL"
LIVE_DOUYIN_ENV = "MEDIADL_LIVE_DOUYIN_URL"


def _live_value(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.skip(f"set {name} to run this live test")
    return value


def _live_pin_id() -> str:
    pin_id = pin_id_from_url(_live_value(LIVE_PIN_ENV))
    if pin_id is None:
        pytest.skip(f"{LIVE_PIN_ENV} must contain a numeric Pinterest pin id or URL")
    return pin_id


@pytest.mark.live
def test_live_carousel_pin_metadata() -> None:
    pin_id = _live_pin_id()
    with PinterestAPI() as api:
        pin = api.fetch_pin(pin_id)
    assert pin.pin_id == pin_id
    assert pin.kind in {PinKind.CAROUSEL, PinKind.STORY, PinKind.VIDEO}
    assert pin.video_slots
    media = pin.video_slots[0].pick_format(720)
    assert media is not None
    assert media.url.startswith("http")


@pytest.mark.live
def test_live_slot_download(tmp_path: Path) -> None:
    pin_id = _live_pin_id()
    with PinterestAPI() as api:
        pin = api.fetch_pin(pin_id)
        media = pin.slots[0].pick_format(720)
        assert media is not None
        dest = tmp_path / "slot0.mp4"
        download_direct(api.client, media.url, dest)
    assert dest.stat().st_size > 0
    assert len(sha256_file(dest)) == 64


@pytest.mark.live
def test_live_x_video_metadata() -> None:
    url = _live_value(LIVE_X_ENV)
    source = resolve(url)
    try:
        pin = source.fetch(url, FetchOptions())
    finally:
        source.close()
    assert pin.provider == "twitter"
    assert pin.extractor == "twitter"
    assert pin.video_slots
    media = pin.video_slots[0].formats[0]
    assert media.url
    assert media.duration_s is None or media.duration_s > 0


@pytest.mark.live
def test_live_douyin_video_metadata() -> None:
    url = _live_value(LIVE_DOUYIN_ENV)
    if find_chrome() is None:
        pytest.skip("Chrome/Chromium is required for the Douyin embed player")
    source = resolve(url)
    try:
        pin = source.fetch(url, FetchOptions())
    finally:
        source.close()
    assert pin.provider == "douyin"
    assert pin.video_slots
    media = pin.video_slots[0].formats[0]
    assert media.url.startswith("http")
    assert media.duration_s is None or media.duration_s > 0
