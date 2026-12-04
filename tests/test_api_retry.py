from __future__ import annotations

import json

import httpx
import pytest

from mediadl.api import PinterestAPI, parse_browser_spec
from mediadl.models import MediaUnavailableError, NetworkBlockedError

from .conftest import load_fixture


def make_api(handler, *, retries: int = 5, backoff: float = 0.01):
    calls: list[httpx.Request] = []
    sleeps: list[float] = []
    retry_events: list[tuple[int, int, str, float]] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    client = httpx.Client(transport=httpx.MockTransport(wrapped))
    api = PinterestAPI(
        client=client,
        retries=retries,
        backoff=backoff,
        sleep=sleeps.append,
        on_retry=lambda *event: retry_events.append(event),
    )
    return api, calls, sleeps, retry_events


def test_retries_ssl_eof_then_succeeds() -> None:
    ok = load_fixture("carousel_pin.json")
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise httpx.ConnectError("SSL: UNEXPECTED_EOF_WHILE_READING", request=request)
        return httpx.Response(200, json=ok)

    api, calls, sleeps, events = make_api(handler, retries=5, backoff=0.5)
    pin = api.fetch_pin("1234567890123456789")
    assert pin.pin_id == "1234567890123456789"
    assert len(calls) == 3
    assert sleeps == [0.5, 1.0]
    assert [event[0] for event in events] == [1, 2]
    assert "UNEXPECTED_EOF" in events[0][2]


def test_retries_403_then_succeeds() -> None:
    ok = load_fixture("carousel_pin.json")
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] < 3:
            return httpx.Response(403, text="blocked")
        return httpx.Response(200, json=ok)

    api, calls, _, _ = make_api(handler, retries=4)
    assert api.fetch_pin("1234567890123456789").kind.value == "carousel"
    assert len(calls) == 3


def test_persistent_403_reports_network_block() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, text="blocked")

    api, calls, sleeps, _ = make_api(handler, retries=3, backoff=0.01)
    with pytest.raises(NetworkBlockedError) as excinfo:
        api.fetch_pin("1234567890123456789")
    assert len(calls) == 3
    assert len(sleeps) == 2
    message = str(excinfo.value)
    assert "after 3 attempts" in message
    assert "cookies-from-browser" in message


def test_404_is_not_retried() -> None:
    not_found = load_fixture("not_found.json")
    api, calls, sleeps, _ = make_api(lambda request: httpx.Response(404, json=not_found))
    with pytest.raises(MediaUnavailableError, match="Pin not found"):
        api.fetch_pin("1")
    assert len(calls) == 1
    assert sleeps == []


def test_failure_envelope_for_missing_pin_is_not_retried() -> None:
    failure = {
        "resource_response": {
            "status": "failure",
            "data": None,
            "error": {"message": "Pin not found.", "http_status": 404, "code": 50},
        }
    }
    api, calls, _, _ = make_api(lambda request: httpx.Response(200, json=failure))
    with pytest.raises(MediaUnavailableError, match="Pin not found"):
        api.fetch_pin("1")
    assert len(calls) == 1


def test_failure_envelope_login_is_reported_without_retry() -> None:
    failure = {
        "resource_response": {
            "status": "failure",
            "data": None,
            "error": {"message": "Login required", "http_status": 401},
        }
    }
    api, calls, _, _ = make_api(lambda request: httpx.Response(200, json=failure))
    with pytest.raises(MediaUnavailableError, match="cookies-from-browser"):
        api.fetch_pin("1234567890123456789")
    assert len(calls) == 1


def test_empty_success_data_is_retried() -> None:
    empty = load_fixture("empty_data.json")
    ok = load_fixture("carousel_pin.json")
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(200, json=empty if attempts["count"] < 3 else ok)

    api, calls, _, _ = make_api(handler, retries=4)
    assert api.fetch_pin("1234567890123456789").pin_id == "1234567890123456789"
    assert len(calls) == 3


def test_persistent_empty_data_raises_network_error() -> None:
    empty = load_fixture("empty_data.json")
    api, calls, _, _ = make_api(lambda request: httpx.Response(200, json=empty), retries=3)
    with pytest.raises(NetworkBlockedError, match="after 3 attempts"):
        api.fetch_pin("1234567890123456789")
    assert len(calls) == 3


def test_non_json_is_retried() -> None:
    ok = load_fixture("carousel_pin.json")
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(200, text="<html>blocked</html>")
        return httpx.Response(200, json=ok)

    api, calls, _, _ = make_api(handler, retries=3)
    assert api.fetch_pin("1234567890123456789").pin_id == "1234567890123456789"
    assert len(calls) == 2


def test_request_uses_pinresource_payload() -> None:
    ok = load_fixture("carousel_pin.json")
    api, calls, _, _ = make_api(lambda request: httpx.Response(200, json=ok))
    api.fetch_pin("1234567890123456789")
    request = calls[0]
    assert request.url.path == "/resource/PinResource/get/"
    payload = json.loads(request.url.params["data"])
    assert payload == {
        "options": {"field_set_key": "unauth_react_main_pin", "id": "1234567890123456789"}
    }
    assert request.headers["X-Pinterest-PWS-Handler"] == "www/[username].js"


def test_parse_browser_spec() -> None:
    assert parse_browser_spec("chrome") == ("chrome", None)
    assert parse_browser_spec("chrome:Profile 1") == ("chrome", "Profile 1")
    assert parse_browser_spec(" Firefox ") == ("firefox", None)


def test_resolve_pin_it_short_url() -> None:
    ok = load_fixture("carousel_pin.json")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "pin.it":
            return httpx.Response(
                302, headers={"Location": "https://www.pinterest.com/pin/1234567890123456789/"}
            )
        return httpx.Response(200, json=ok)

    client = httpx.Client(
        transport=httpx.MockTransport(handler),
        follow_redirects=True,
    )
    api = PinterestAPI(client=client)
    assert (
        api.resolve_url("https://pin.it/abc123")
        == "https://www.pinterest.com/pin/1234567890123456789/"
    )


def test_retries_ssl_with_unittest_mock() -> None:
    from unittest.mock import Mock

    from mediadl.api import PIN_RESOURCE_URL

    request = httpx.Request("GET", PIN_RESOURCE_URL)
    ok = httpx.Response(200, json=load_fixture("carousel_pin.json"), request=request)
    fake_client = Mock()
    fake_client.get.side_effect = [
        httpx.ConnectError("SSL: UNEXPECTED_EOF_WHILE_READING", request=request),
        ok,
    ]
    api = PinterestAPI(client=fake_client, retries=3, sleep=lambda _: None)
    assert api.fetch_pin("1234567890123456789").kind.value == "carousel"
    assert fake_client.get.call_count == 2


def test_retries_403_with_unittest_mock() -> None:
    from unittest.mock import Mock

    from mediadl.api import PIN_RESOURCE_URL

    request = httpx.Request("GET", PIN_RESOURCE_URL)
    fake_client = Mock()
    fake_client.get.side_effect = [
        httpx.Response(403, request=request),
        httpx.Response(200, json=load_fixture("carousel_pin.json"), request=request),
    ]
    api = PinterestAPI(client=fake_client, retries=3, sleep=lambda _: None)
    assert api.fetch_pin("1234567890123456789").pin_id == "1234567890123456789"
    assert fake_client.get.call_count == 2


def test_load_pinterest_cookies_filters_domains(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    import yt_dlp.cookies

    from mediadl.api import load_pinterest_cookies

    def cookie(domain: str, name: str):
        return SimpleNamespace(domain=domain, name=name, value="v", path="/")

    jar = [
        cookie("pinterest.com", "pinterest-com"),
        cookie(".pinterest.co.uk", "pinterest-co-uk"),
        cookie("pinimg.com", "pinimg"),
        cookie("notpinterest.com", "notpinterest"),
        cookie("evilpinimg.com", "evilpinimg"),
    ]
    monkeypatch.setattr(yt_dlp.cookies, "extract_cookies_from_browser", lambda *args, **kwargs: jar)

    cookies = load_pinterest_cookies("chrome")
    assert {item.name for item in cookies.jar} == {
        "pinterest-com",
        "pinterest-co-uk",
        "pinimg",
    }
