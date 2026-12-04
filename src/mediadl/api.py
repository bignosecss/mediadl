"""Pinterest PinResource client with retries for an unfriendly edge."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

import httpx

from .models import (
    CookieLoadError,
    MediaUnavailableError,
    NetworkBlockedError,
    Pin,
)
from .parse import (
    canonical_pin_url,
    is_pinimg_domain,
    is_pinterest_domain,
    is_pinterest_host,
    parse_pin_response,
)

PIN_RESOURCE_URL = "https://www.pinterest.com/resource/PinResource/get/"
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_HEADERS = {
    "User-Agent": DEFAULT_USER_AGENT,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "X-Pinterest-PWS-Handler": "www/[username].js",
}
RETRYABLE_STATUS = {403, 408, 425, 429, 500, 502, 503, 504}
RetryCallback = Callable[[int, int, str, float], None]


def _exception_summary(exc: BaseException) -> str:
    detail = str(exc).strip() or exc.__class__.__name__
    return f"{exc.__class__.__name__}: {detail}"


def _error_message(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    response_data = body.get("resource_response") if isinstance(body, dict) else None
    if not isinstance(response_data, dict):
        return None
    error = response_data.get("error")
    if isinstance(error, dict):
        message = error.get("message")
        if isinstance(message, str) and message.strip():
            return message.strip()
    message = response_data.get("message")
    return message.strip() if isinstance(message, str) and message.strip() else None


class PinterestAPI:
    """Small wrapper around the PinResource endpoint used by Pinterest's web client.

    Every request is retried with exponential backoff. Pinterest intermittently
    resets TLS connections from some IP ranges, answers 403/429, or returns a
    success envelope with ``data: null``.
    """

    def __init__(
        self,
        *,
        client: httpx.Client | None = None,
        retries: int = 5,
        timeout: float = 30.0,
        backoff: float = 1.0,
        sleep: Callable[[float], None] = time.sleep,
        cookies: httpx.Cookies | None = None,
        on_retry: RetryCallback | None = None,
    ) -> None:
        if retries < 1:
            raise ValueError("retries must be at least 1")
        self.retries = retries
        self.backoff = backoff
        self._sleep = sleep
        self._on_retry = on_retry
        self._owns_client = client is None
        self.client = client or httpx.Client(
            timeout=httpx.Timeout(timeout),
            follow_redirects=True,
            headers=DEFAULT_HEADERS,
            cookies=cookies,
        )

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def __enter__(self) -> PinterestAPI:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _retry(self, attempt: int, reason: str) -> None:
        delay = min(self.backoff * (2 ** (attempt - 1)), 30.0)
        if self._on_retry is not None:
            self._on_retry(attempt, self.retries, reason, delay)
        self._sleep(delay)

    def _get_pin_data(self, pin_id: str) -> dict[str, Any]:
        options = {"field_set_key": "unauth_react_main_pin", "id": pin_id}
        params = {"data": json.dumps({"options": options}, separators=(",", ":"))}
        headers = {**DEFAULT_HEADERS, "Referer": canonical_pin_url(pin_id)}
        last_reason = "no response"

        for attempt in range(1, self.retries + 1):
            try:
                response = self.client.get(PIN_RESOURCE_URL, params=params, headers=headers)
            except httpx.HTTPError as exc:
                last_reason = _exception_summary(exc)
                if attempt < self.retries:
                    self._retry(attempt, last_reason)
                continue

            if response.status_code == 404:
                message = _error_message(response) or "Pin not found."
                raise MediaUnavailableError(f"Pin {pin_id} is unavailable: {message}")

            if response.status_code in (401, 403):
                message = _error_message(response) or f"HTTP {response.status_code}"
                last_reason = f"HTTP {response.status_code} ({message})"
                if attempt < self.retries:
                    self._retry(attempt, last_reason)
                continue

            if response.status_code in RETRYABLE_STATUS:
                last_reason = f"HTTP {response.status_code}"
                if attempt < self.retries:
                    self._retry(attempt, last_reason)
                continue

            if response.status_code != 200:
                raise MediaUnavailableError(
                    f"Pinterest refused pin {pin_id} with HTTP {response.status_code}."
                )

            try:
                envelope = response.json()
            except ValueError:
                last_reason = "Pinterest returned non-JSON content"
                if attempt < self.retries:
                    self._retry(attempt, last_reason)
                continue

            resource = envelope.get("resource_response") if isinstance(envelope, dict) else None
            if not isinstance(resource, dict):
                last_reason = "Pinterest response is missing resource_response"
                if attempt < self.retries:
                    self._retry(attempt, last_reason)
                continue

            status = resource.get("status")
            data = resource.get("data")
            if status == "success" and data:
                return data

            error = resource.get("error") if isinstance(resource.get("error"), dict) else {}
            message = (error.get("message") or resource.get("message") or "").strip()
            http_status = error.get("http_status")
            api_code = error.get("api_error_code") or error.get("code")
            lowered = message.lower()

            if (
                http_status == 404
                or api_code == 50
                or "not found" in lowered
                or "deleted" in lowered
            ):
                detail = message or "Pin not found."
                raise MediaUnavailableError(f"Pin {pin_id} is unavailable: {detail}")

            if (
                http_status in (401, 403)
                or "login" in lowered
                or "private" in lowered
                or "permission" in lowered
            ):
                detail = message or f"HTTP {http_status}"
                raise MediaUnavailableError(
                    f"Pin {pin_id} needs an authenticated session ({detail}). "
                    "Retry with --cookies-from-browser chrome after logging in."
                )

            last_reason = message or "Pinterest returned an empty response"
            if attempt < self.retries:
                self._retry(attempt, last_reason)

        raise NetworkBlockedError(
            f"Could not read pin {pin_id} after {self.retries} attempts. "
            "Pinterest throttles TLS connections from some IPs; the last error was: "
            f"{last_reason}. Check the network and retry, or pass "
            "--cookies-from-browser chrome if the pin is private."
        )

    def fetch_pin(self, pin_id: str, source_url: str | None = None) -> Pin:
        data = self._get_pin_data(pin_id)
        return parse_pin_response(
            data,
            source_url=source_url or canonical_pin_url(pin_id),
            pin_id=pin_id,
        )

    def resolve_url(self, url: str, *, retries: int | None = None) -> str:
        """Follow a pin.it short link to the canonical Pinterest URL."""
        host = (urlparse(url).hostname or "").lower()
        if host != "pin.it":
            return url
        attempts = retries or self.retries
        last_reason = "no response"
        for attempt in range(1, attempts + 1):
            try:
                response = self.client.get(url, follow_redirects=True)
            except httpx.HTTPError as exc:
                last_reason = _exception_summary(exc)
            else:
                if response.status_code == 200 and is_pinterest_host(str(response.url)):
                    return str(response.url)
                last_reason = f"HTTP {response.status_code} for {response.url}"
            if attempt < attempts:
                delay = min(self.backoff * (2 ** (attempt - 1)), 30.0)
                if self._on_retry is not None:
                    self._on_retry(attempt, attempts, last_reason, delay)
                self._sleep(delay)
        raise NetworkBlockedError(
            f"Could not resolve short link {url} after {attempts} attempts: {last_reason}"
        )


def parse_browser_spec(spec: str) -> tuple[str, str | None]:
    """Split ``chrome:Profile 1`` into browser and profile."""
    browser, _, profile = spec.partition(":")
    browser = browser.strip().lower()
    if not browser:
        raise CookieLoadError("--cookies-from-browser needs a browser name, e.g. chrome")
    return browser, profile.strip() or None


def load_pinterest_cookies(spec: str) -> httpx.Cookies:
    """Read Pinterest cookies from a local browser for private pins.

    This uses yt-dlp's browser-cookie reader so macOS Keychain / Chrome
    decryption quirks stay in one place.
    """
    browser, profile = parse_browser_spec(spec)
    try:
        from yt_dlp.cookies import extract_cookies_from_browser

        jar = extract_cookies_from_browser(browser, profile)
    except Exception as exc:  # yt-dlp raises several browser-specific errors
        raise CookieLoadError(
            f"Could not read cookies from {spec}: {_exception_summary(exc)}"
        ) from exc

    cookies = httpx.Cookies()
    found = 0
    for cookie in jar:
        domain = (cookie.domain or "").lower().lstrip(".")
        if not (is_pinterest_domain(domain) or is_pinimg_domain(domain)):
            continue
        cookies.set(
            cookie.name,
            cookie.value,
            domain=cookie.domain or ".pinterest.com",
            path=cookie.path or "/",
        )
        found += 1
    if not found:
        raise CookieLoadError(
            f"No Pinterest cookies found in {spec}. Log in to pinterest.com in that "
            "browser first, then retry."
        )
    return cookies
