from __future__ import annotations

import json
from pathlib import Path

import pytest

from mediadl.models import Pin
from mediadl.parse import parse_pin_response

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


@pytest.fixture
def carousel_pin() -> Pin:
    return parse_pin_response(load_fixture("carousel_pin.json"))


@pytest.fixture
def video_pin() -> Pin:
    return parse_pin_response(load_fixture("video_pin.json"))


@pytest.fixture
def story_pin() -> Pin:
    return parse_pin_response(load_fixture("story_pin.json"))


@pytest.fixture
def embed_pin() -> Pin:
    return parse_pin_response(load_fixture("embed_pin.json"))


@pytest.fixture
def image_pin() -> Pin:
    return parse_pin_response(load_fixture("image_pin.json"))
