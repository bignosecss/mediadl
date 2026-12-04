# Pinterest carousel and story pins

This note explains why `mediadl` uses Pinterest's PinResource endpoint for
carousel and story pins, what the response looks like, and how the download
path is organized. It describes implementation details, not a promise of
access. Read the project's [legal and responsible use](../README.md#legal-and-responsible-use)
section first.

## Why yt-dlp alone is not enough

At the time of writing, the minimum supported yt-dlp version is `2026.10.26`.
Its `PinterestIE._extract_video` method collects formats from two places:

1. `data.videos.video_list` for an ordinary video pin.
2. `data.story_pin_data.pages[].blocks[].video.video_list` for a story pin.

It does not read `data.carousel_data.carousel_slots`. A carousel pin has:

```text
data.videos        == null
data.story_pin_data == null
data.carousel_data.carousel_slots == [ ... N pages ... ]
```

yt-dlp therefore sees zero formats and reports:

```text
ERROR: [Pinterest] <pin_id>: No video formats found!
```

The carousel data is present in the same PinResource response that the
Pinterest web client uses:

```text
data.carousel_data.carousel_slots[i].videos.video_list.<FORMAT_ID>
```

Each `video_list` entry typically includes:

| Field | Meaning |
|---|---|
| `url` | Direct MP4 or HLS playlist URL |
| `width`, `height` | Pixel dimensions |
| `duration` | Duration in milliseconds |
| `thumbnail` | Preview image URL |

A page may have no `videos.video_list`. Such pages are kept in the parsed slot
list so numbering stays stable; they are reported as `image-only` or `no video`
and are not downloaded.

## PinResource request

The client calls the undocumented PinResource endpoint used by the web client:

```http
GET https://www.pinterest.com/resource/PinResource/get/?data=<urlencoded JSON>
```

The `data` parameter is a JSON object:

```json
{"options":{"field_set_key":"unauth_react_main_pin","id":"<pin_id>"}}
```

The request uses a browser-like `User-Agent` and `Accept` header, plus the
`X-Pinterest-PWS-Handler` header, for compatibility with the endpoint. These
headers are not authentication and do not bypass access controls.

This endpoint is not a documented public API. Automated access and
browser-compatible request headers may violate Pinterest's terms of service.
The endpoint may change, rate-limit, or block requests at any time, and the
fields below may disappear without notice. Pins visible without a session do
not require a login; private or login-gated pins need cookies from a logged-in
browser, supplied with `--cookies-from-browser`.

A successful response has the form:

```json
{
  "resource_response": {
    "status": "success",
    "data": { "...": "pin data" }
  }
}
```

The parser also accepts the `data` object on its own, which keeps fixture tests
simple. `resource_response.status` values other than `success`, or a missing
`data`, are turned into readable errors.

## Format selection and de-duplication

`parse_media_list` walks `video_list` in response order. Pinterest often points
`V_HLSV4` and `V_HLSV3_MOBILE` at the same `.m3u8` URL; the parser drops
duplicate URLs and keeps the first format ID it saw. A format is treated as HLS
when its ID contains `hls` or its URL path ends in `.m3u8`.

When downloading a Pinterest slot, `Slot.pick_format(quality)` prefers direct
formats over HLS formats. Within a group it selects the format with the largest
short side that is at most `--quality` (default 720). If every format is above
the cap, it selects the smallest available format. The short side is used
because Pinterest labels portrait 720×900 media as `V_720P`; comparing heights
alone would select the wrong rendition. The tool cannot produce a higher
rendition than the source exposes.

If the selected format is direct, it is streamed with `httpx`. If it is HLS,
the URL is handed to yt-dlp, which uses ffmpeg to remux it.

## Routing by pin type

| Pin type | Metadata | Download |
|---|---|---|
| Ordinary video pin | PinResource `videos.video_list` | yt-dlp first; PinResource direct fallback |
| Carousel | PinResource `carousel_data.carousel_slots` | Direct Pinimg format per slot; HLS via yt-dlp |
| Story | PinResource `story_pin_data.pages[].blocks[].video` | Direct Pinimg format per video block; HLS via yt-dlp |
| Embedded video | PinResource `embed.src` | yt-dlp on the embed URL |
| Board / collection | yt-dlp `PinterestCollection` | yt-dlp playlist mode |

Carousel slot numbering follows pages, including image-only pages; those pages
stay in the slot list so numbering is stable and they are reported under
`skipped`. Story slot numbering follows video blocks only. A story page or block
with no video is not given a slot, is not numbered, and does not appear under
`skipped`. For stories, `--slot` therefore refers to the video-slot ordinal,
not the page index.

For an ordinary pin, the PinResource metadata is still useful: if yt-dlp is
blocked, the direct `video_list` URL is a fallback. For carousel and story
pins, the title/description of each page is kept when available, and the pin
description's numbered list is used to build filenames.

## Filename slugs

Carousel and story pins often have a description like:

```text
1. Example Window
2. Example Text
3. Example Transition
4. Example Cursor
```

The parser extracts those numbered items. If the number of items is one less
than the number of video slots, the names are aligned from the end, because the
first slot is commonly an unlisted cover. A slot with no matching name falls
back to its own title, then to `video<NN>`.

This only affects filenames. It does not reorder downloads. For carousels,
`--slot` uses the original 0-based page index; for stories, it uses the
video-slot ordinal.

## Retries and network behavior

Pinterest intermittently resets TLS connections from some networks, answers
with 403/429, or returns a `success` envelope with `data: null`. `mediadl`
retries these cases with exponential backoff (default 5 attempts, roughly 1s,
2s, 4s, ... capped at 30s). Direct media downloads retry connection errors and
403/408/425/429 and 500/502/503/504 responses; other 4xx responses such as
400, 401, or 405 fail immediately. yt-dlp also performs its own internal
retries while downloading, so the total number of network attempts can exceed
`--retries`. A 404 or an explicit "not found" / "deleted" / "private" response
is not treated as transient.

Downloads are sequential. A carousel is processed one page at a time; there is
no parallel scraping of boards or profiles. Respect the site's rate limits and
do not use the tool for bulk collection.

## Maintenance

The response shape is not a documented, stable API. If Pinterest changes field
names or the `field_set_key`, parsing will fail or return empty slots. The
repository keeps structural samples in `tests/fixtures/` so the offline suite
can detect parser regressions. Every identifier, URL, and free-text field in
those samples is synthesized; they are not records of real pins or accounts.
To update:

1. Record a fresh response for each pin shape you care about.
2. Replace uploader names, usernames, IDs, board names and URLs, titles,
   descriptions, SEO descriptions, and media or third-party links with
   placeholder data. Keep the structural fields and the numbered list that slug
   tests depend on.
3. Update `parse.py` and the fixture expectations together.
4. Run `uv run pytest`, `uv run ruff check .`, and `uv run ruff format --check .`.

The live tests (`uv run pytest -m live`) are opt-in and are not run in CI,
because they depend on Pinterest's availability and on content that may be
removed or made private. Set `MEDIADL_LIVE_PIN` (and `MEDIADL_LIVE_X_URL` for
the X test) to targets you are allowed to fetch; each test skips when its
variable is unset.
