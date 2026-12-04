# mediadl

[English](README.md) | [简体中文](README.zh-CN.md)

[![CI](https://github.com/bignosecss/mediadl/actions/workflows/ci.yml/badge.svg)](https://github.com/bignosecss/mediadl/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

`mdl` is a command-line media downloader. Pinterest has a dedicated path for
pins, carousels, stories, and boards; every other supported site goes through
[yt-dlp](https://github.com/yt-dlp/yt-dlp).

It is a small wrapper, not a platform client: give it a URL, and it writes the
media files plus a JSON manifest.

## Features

- One CLI for multiple sources. Source selection is automatic.
- Pinterest video pins, multi-page carousel/story pins, boards, and embedded
  videos.
- X/Twitter posts, including posts with multiple videos.
- Any other site with a yt-dlp extractor.
- Per-slot downloads, JSON output, and a manifest with sizes and SHA-256
  checksums.
- Retries with exponential backoff for transient network failures.
- Optional browser cookies for content that requires a logged-in session.

## Supported sources

| Source | What | URL examples | Handling |
|---|---|---|---|
| Pinterest | pin, carousel, story, board | `pinterest.com/pin/<pin_id>/`, `pin.it/<short>`, `pinterest.com/<user>/<board>/` | Dedicated `PinterestSource`: the undocumented PinResource endpoint used by Pinterest's web client for pin metadata and carousel/story downloads; yt-dlp for boards, embeds, and ordinary-pin downloads |
| X/Twitter | posts, including multi-video posts | `x.com/<user>/status/<tweet_id>`, `twitter.com/<user>/status/<tweet_id>` | `YtDlpSource` |
| Other sites | anything with a yt-dlp extractor | any `http(s)` URL | `YtDlpSource`; see the [yt-dlp supported sites list](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md) |

Pinterest support covers video content. Image-only pages inside a carousel are
reported as skipped. Story pins are numbered by video block only; story pages
with no video are not numbered and do not appear under `skipped`. A pin with no
video at all is reported as an error, and nothing is downloaded.

## Install

`mediadl` is not yet on PyPI. Install it from the Git repository with
[uv](https://docs.astral.sh/uv/):

```bash
uv tool install git+https://github.com/bignosecss/mediadl
```

Or work from a checkout:

```bash
git clone https://github.com/bignosecss/mediadl.git
cd mediadl
uv sync
uv run mdl --help
```

To install the checkout itself as a tool:

```bash
uv tool install .
```

Python 3.11 or newer is required. `uv` can fetch a suitable interpreter if one
is not already installed.

### ffmpeg (optional)

`mdl` does not bundle ffmpeg. yt-dlp uses it when a download needs an HLS
remux or separate video and audio streams merged. Downloads that are already a
single MP4 do not need it.

macOS:

```bash
brew install ffmpeg
```

Debian/Ubuntu:

```bash
sudo apt install ffmpeg
```

On Windows, install ffmpeg from [ffmpeg.org](https://ffmpeg.org/download.html)
or a package manager and make sure `ffmpeg` is on `PATH`. Check the install
with `ffmpeg -version`.

## Quick start

Any site yt-dlp supports:

```bash
mdl "https://vimeo.com/<video_id>" --out media
```

Example output (abridged):

```text
✓ slot 00 12.3 MiB → <video_id>_slot00_example-title.mp4
1 file(s) · 12.3 MiB · media/<video_id>
manifest: media/<video_id>/manifest.json
```

A Pinterest pin:

```bash
mdl "https://www.pinterest.com/pin/<pin_id>/" --out media
```

A Pinterest board:

```bash
mdl "https://www.pinterest.com/<board_owner>/<board>/" --out media
```

An X/Twitter post:

```bash
mdl "https://x.com/<user>/status/<tweet_id>" --out media
```

The commands use placeholders. Replace them with URLs you are allowed to
download; see [Legal and responsible use](#legal-and-responsible-use).

## Usage

### Pinterest

**Ordinary video pins.** The pin is read through the undocumented PinResource
endpoint used by Pinterest's web client so the tool has its metadata. The file
is downloaded by yt-dlp with its `bv*+ba/b` format selector; if yt-dlp fails,
the PinResource `video_list` is used as a fallback.

```bash
mdl "https://www.pinterest.com/pin/<pin_id>/" --out media
```

Example output (abridged):

```text
✓ slot 00 17.6 MiB → <pin_id>_slot00_example-title.mp4
1 file(s) · 17.6 MiB · media/<pin_id>
manifest: media/<pin_id>/manifest.json
```

**Carousel pins.** A carousel has one slot per page, numbered from 0. Video
pages are downloaded and image-only pages are skipped. `--slot` targets one
page only:

```bash
mdl "https://www.pinterest.com/pin/<pin_id>/" --slot 1
```

Without `--slot`, every video page is downloaded. Image-only carousel pages are
listed under `skipped` in the result and the manifest; targeting one with
`--slot` is an error. Abridged output for the no-slot case:

```text
✓ slot 00 546.4 KiB → <pin_id>_slot00_example-window.mp4
✓ slot 01 89.4 KiB → <pin_id>_slot01_example-text.mp4
Skipped: 2: image-only
2 file(s) · 635.8 KiB · media/<pin_id>
manifest: media/<pin_id>/manifest.json
```

That example is a three-page carousel with two videos and two numbered names.
It is not the six-slot fixture used by the test suite.

**Story pins.** A story has one slot per video block, numbered from 0 in block
order. Story pages with no video are not numbered and do not appear under
`skipped`. `--slot` uses the video slot number, not the page number. For
example, `--slot 0` selects the first video block even if it sits on the third
story page.

**Boards.** A board URL is handled by yt-dlp's `PinterestCollection` extractor.
Files are written to `media/<board-title>/`. `--slot` does not apply to boards;
passing it is an error. If some entries fail, the failures are recorded in
`manifest.json` and the process exits with code 1. An item for which yt-dlp
produces no entry is recorded as a failure with id `unknown` rather than being
dropped silently. If nothing is downloaded and no per-entry failure is
recorded, the command exits with a readable error instead of an empty success.
The summary line looks like:

```text
2 file(s) · 31.1 MiB · media/<board-title>
manifest: media/<board-title>/manifest.json
```

**Embedded video.** Pins that wrap a third-party player (for example Vimeo)
are passed to yt-dlp as an embed URL.

### X/Twitter

X/Twitter goes through yt-dlp. A post with one video produces one slot. A post
with several videos produces a playlist, and each entry becomes a slot:

```bash
mdl "https://x.com/<user>/status/<tweet_id>" --out media
```

Example output (abridged):

```text
✓ slot 00 32.1 MiB → <tweet_id>_slot00_example-title.mp4
1 file(s) · 32.1 MiB · media/<tweet_id>
manifest: media/<tweet_id>/manifest.json
```

Use `--slot` to download a single entry from a multi-video post. The slot is
0-based, and the CLI maps it to yt-dlp's 1-based `playlist_items`. yt-dlp also
handles the site's authentication headers, HLS/DASH manifests, and audio/video
merging.

### Other sites

Pass any `http(s)` URL that yt-dlp can extract. The generic source reads the
metadata with yt-dlp, maps playlist entries to slots, and downloads through
yt-dlp. No site-specific code is required:

```bash
mdl "https://example.com/video/<id>" --out media
```

If yt-dlp has no extractor for the URL, `mdl` reports an `Unsupported URL`
error and exits with code 2.

### JSON output

`--json` writes one JSON object to stdout. Progress messages, retry notices,
and the one-line source summary go to stderr, so stdout stays machine-readable:

```bash
mdl "https://www.pinterest.com/pin/<pin_id>/" --json > result.json
```

The exit code still reflects the outcome. `--json` does not imply
`--no-manifest`; disable the manifest separately if you do not want it.

### Cookies

Use `--cookies-from-browser` when the content requires a logged-in session:

```bash
mdl "https://www.pinterest.com/pin/<pin_id>/" --cookies-from-browser chrome
mdl "https://x.com/<user>/status/<tweet_id>" --cookies-from-browser "chrome:Profile 1"
```

The value is a browser name, optionally followed by a profile. yt-dlp supports
the common browsers (for example `chrome`, `firefox`, `safari`, `edge`); the
exact list depends on the yt-dlp version and the operating system.

For Pinterest requests, the browser cookie store is read locally and filtered
to Pinterest and Pinimg domains before the API client uses it. For the generic
yt-dlp path, yt-dlp reads the browser store itself and supplies the cookies its
extractor asks for. Cookies are sent only to the site being accessed; `mediadl`
does not send them to the author or any unrelated service. Using cookies may
violate a site's terms of service, and the risk is yours. Do not share cookie
files or browser profiles.

### Retries and exit codes

Every network request is attempted up to `--retries` times (default 5) with
exponential backoff: roughly 1s, 2s, 4s, and so on, capped at 30s. Retries
cover connection resets, TLS EOF errors, HTTP 403/408/425/429 and
500/502/503/504, and incomplete downloads. yt-dlp also performs its own
internal retries while downloading, so the total number of network attempts can
exceed `--retries`. A 404, a missing pin, or a login wall is not retried
indefinitely.

| Exit code | Meaning |
|---|---|
| `0` | All requested files were written |
| `1` | At least one slot or entry failed to download, or an unexpected error occurred |
| `2` | Readable error before or during metadata fetch: unsupported URL, missing/private content, invalid arguments, or fetch failure after retries |
| `130` | Interrupted with Ctrl-C |

## Options

| Option | Default | Description |
|---|---|---|
| `URL` | required | Pinterest pin/board URL or any `http(s)` URL yt-dlp supports |
| `--out DIR` | `media` | Output root. Each pin or post is written under `DIR/<source_id>/` |
| `--slot N` | all slots | Download one 0-based carousel page, story video slot, or playlist item. Not valid for boards |
| `--quality P` | `720` | Preferred maximum short side for Pinterest direct pinimg renditions (carousel, story, and the ordinary-pin API fallback); HLS fallback selects among available HLS renditions; does not cap yt-dlp's main path |
| `--json` | off | Print a machine-readable result to stdout |
| `--manifest`, `--no-manifest` | on | Write `manifest.json` next to the files |
| `--cookies-from-browser BROWSER[:PROFILE]` | off | Read cookies from a logged-in browser for Pinterest requests and yt-dlp, e.g. `chrome`, `chrome:Profile 1` |
| `--retries N` | `5` | Attempts per network request, with exponential backoff |
| `--debug` | off | Show a traceback for unexpected failures |
| `--version` | | Print the version and exit |
| `-h`, `--help` | | Show help and exit |

`--quality` applies only to Pinterest direct pinimg renditions: carousel and
story pages, and the `video_list` fallback for ordinary pins. It does not
constrain the yt-dlp path (ordinary pins, boards, embeds, and other sites).
When a slot has no direct rendition, the HLS fallback is used; there,
`--quality` selects among the available HLS renditions. The value is applied by
short side, not height. Pinterest labels a portrait 720×900 video `V_720P`, so
comparing heights alone would be misleading. If every available rendition is
above the requested value, the smallest one is used; the tool cannot produce a
higher rendition than the source offers.

## Output layout

```text
media/
└── <source_id>/
    ├── <source_id>_slot00_<slug>.<ext>
    ├── <source_id>_slot01_<slug>.<ext>
    ├── ...
    └── manifest.json
```

For Pinterest pins and X/Twitter posts, `<source_id>` is the pin ID or tweet
ID. Board downloads use a slug of the board title instead:
`media/<board-title>/`, with yt-dlp's `%(id)s_%(title).80s.%(ext)s` naming.

Pin and post files use `<source_id>_slot<NN>_<slug>.<ext>`. Pinterest direct
downloads are `.mp4`. When yt-dlp produces the file, the actual container
extension is kept (`.mp4`, `.webm`, `.mkv`, or `.mov`); `mediadl` does not
rename a WebM or Matroska file to `.mp4`. The manifest and the terminal output
report the real filename.

On Windows, the source ID is reduced to a single safe path component: illegal
characters and control characters are replaced with `_`, trailing dots and
spaces are removed, and reserved device names are prefixed with `_`.

- Pinterest slugs come from the numbered list in the pin description. If the
  list is shorter than the number of video pages (common when page 0 is a
  cover), the names are aligned from the end. A page with no matching name
  falls back to its own title, then to `video<NN>`.
- yt-dlp slots use the entry title. A single-video page falls back to the page
  title.

### manifest.json

Unless `--no-manifest` is given, each output directory gets a `manifest.json`.
It is written atomically after the downloads finish. Abridged example:

```json
{
  "pin_id": "<pin_id>",
  "url": "https://www.pinterest.com/pin/<pin_id>/",
  "kind": "carousel",
  "provider": "pinterest",
  "extractor": null,
  "entries": 3,
  "title": "Example carousel",
  "description": "1. Example Window\n2. Example Text",
  "uploader": {
    "name": "Example Creator",
    "username": "example_user",
    "id": "<uploader_id>"
  },
  "domain": "example.com",
  "created_at": "Sun, 25 Oct 2026 11:30:05 +0000",
  "link": "https://example.com/original-post",
  "board": {
    "name": "Example board",
    "url": "https://www.pinterest.com/example_user/example-board/"
  },
  "slots": [
    {
      "index": 0,
      "kind": "video",
      "slug": "example-window",
      "duration_s": 6.0,
      "width": 720,
      "height": 900
    }
  ],
  "fetched_at": "2026-01-01T00:00:00Z",
  "output_dir": "media/<pin_id>",
  "manifest": "media/<pin_id>/manifest.json",
  "files": [
    {
      "slot": 0,
      "filename": "<pin_id>_slot00_example-window.mp4",
      "path": "<pin_id>_slot00_example-window.mp4",
      "size_bytes": 559513,
      "sha256": "<64 hex characters>",
      "duration_s": 6.0,
      "width": 720,
      "height": 900,
      "format_id": "V_720P",
      "url": "https://v1.pinimg.com/videos/...",
      "method": "direct"
    }
  ],
  "skipped": [{ "slot": 2, "reason": "image-only" }],
  "failures": [],
  "total_size_bytes": 559513,
  "source_url": "https://www.pinterest.com/pin/<pin_id>/",
  "source": {
    "provider": "pinterest",
    "extractor": null,
    "url": "https://www.pinterest.com/pin/<pin_id>/",
    "entries": 3
  },
  "tool": { "name": "mediadl", "version": "0.2.0" }
}
```

`method` is `direct` for a Pinimg HTTP download and `yt-dlp` when yt-dlp
produced the file. `skipped` reasons are `image-only` or `no video`.
`failures` contains `{ "slot": <n>, "error": "<message>" }` entries.

For a pin or post manifest, `files[].path` is rewritten relative to the output
directory, and `source` plus `tool` are added. A board manifest uses
`kind: "collection"`, includes `failures`, and has no `tool` block. `--json`
prints the same core object without the manifest-only additions; its
`files[].path` is the path built from `--out`.

The manifest records third-party metadata: uploader name and username, board
name and URL, pin description, and original post link. Review it before sharing
an output directory. `mediadl` has no telemetry; it makes network requests only
for the URL you give it and the endpoints needed to read or download that
content.

## How it works

```text
URL
 │
 ├─ Pinterest host ──> PinterestSource
 │                       ├─ board ───────────> yt-dlp PinterestCollection
 │                       ├─ pin ─────────────> PinResource endpoint
 │                       │    ├─ carousel/story ──> direct Pinimg downloads
 │                       │    │                      (HLS goes through yt-dlp)
 │                       │    ├─ ordinary video ──> yt-dlp, API fallback
 │                       │    └─ embed ────────────> yt-dlp
 │                       └─ image-only / no video ─> error
 │
 └─ any other http(s) ─> YtDlpSource ───────────> yt-dlp
```

Sources implement the `Source` protocol in
[`src/mediadl/sources/base.py`](src/mediadl/sources/base.py):
`name`, `matches`, `is_collection`, `fetch`, `download_slot`, and `close`.

[`src/mediadl/sources/registry.py`](src/mediadl/sources/registry.py) resolves a
URL in order. `PinterestSource` is tried first, so Pinterest pins keep their
dedicated path; any remaining `http(s)` URL goes to `YtDlpSource`. A URL with
no source raises `UnsupportedSourceError`.

The Pinterest path is implemented in
[`src/mediadl/sources/pinterest.py`](src/mediadl/sources/pinterest.py) and
[`src/mediadl/api.py`](src/mediadl/api.py). The PinResource response is parsed
into the shared `Pin` and `Slot` models by
[`src/mediadl/parse.py`](src/mediadl/parse.py). Downloads and yt-dlp wrapping
live in [`src/mediadl/download.py`](src/mediadl/download.py). The CLI in
[`src/mediadl/cli.py`](src/mediadl/cli.py) composes sources and handles output;
site-specific fetching and downloading live in the source modules.

### Adding a platform

1. If yt-dlp already supports the site, no code is needed. `YtDlpSource`
   handles metadata and downloads.
2. If the site needs its own logic, add a module under `src/mediadl/sources/`
   implementing the `Source` protocol. Return a `Pin` with `Slot` objects from
   `fetch`, and a `SlotDownload` from `download_slot`.
3. Register the source in `resolve()` before `YtDlpSource`, so the generic
   fallback does not claim the URL first.
4. Add offline tests with recorded responses and mocked downloads.

## Design note: why Pinterest carousels need PinResource

As of the minimum supported yt-dlp version, its Pinterest extractor reads
`data.videos.video_list` for ordinary video pins and
`data.story_pin_data.pages[].blocks[].video.video_list` for story pins. It does
not read `data.carousel_data.carousel_slots`. For a carousel pin, that leaves
yt-dlp with zero formats and the error:

```text
ERROR: [Pinterest] <pin_id>: No video formats found!
```

The carousel data is available from the undocumented PinResource endpoint used
by the Pinterest web client:

```text
data.carousel_data.carousel_slots[i].videos.video_list.<FORMAT_ID>
```

`mediadl` reads that data, downloads each page's best direct format, and sends
HLS-only renditions to yt-dlp. Story pins use the same approach across multiple
pages, because yt-dlp's story path only takes one `video_list`.

For the request shape, format de-duplication, retry behavior, and maintenance
notes, see [`docs/pinterest-carousel.md`](docs/pinterest-carousel.md).

## Limitations and troubleshooting

- **Private or login-gated content.** Log in to the site in your browser, then
  pass `--cookies-from-browser <browser>`. Cookie extraction can fail if the
  browser is running, uses a non-default profile, or stores cookies behind an
  OS keychain.
- **Pinterest network blocks.** Pinterest intermittently resets TLS
  connections or returns 403/429 from some IP ranges. Requests are retried with
  backoff. If all attempts fail, the error says so instead of printing a raw
  traceback. Waiting and retrying later, or changing networks, may help.
- **Quality ceiling.** `--quality` chooses among the direct renditions Pinterest
  exposes; if none exist, the HLS fallback is used. If a carousel page only has
  a 720p rendition, `--quality 1080` cannot create a 1080p file.
- **ffmpeg.** HLS remuxing and separate audio/video streams need ffmpeg on
  `PATH`. A missing ffmpeg usually shows up as a yt-dlp error during merging.
- **Pinterest changes.** The PinResource field names and `field_set_key` can
  change without notice. The parser is covered by synthesized fixtures; if
  Pinterest changes the response shape, update the fixtures and parser
  together.
- **Boards.** `--slot` is not supported for boards. Board downloads are
  playlists: some entries may be skipped by yt-dlp, and failures are recorded
  in the manifest.
- **Unsupported URLs.** A non-HTTP input or a site yt-dlp does not recognize
  produces an `Unsupported URL` error and exit code 2.

## Testing

The default test suite is offline. It uses the synthesized Pinterest response
samples in `tests/fixtures/` and mocked downloads:

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

Opt-in live tests read their targets from the environment and skip when a
variable is unset:

```bash
MEDIADL_LIVE_PIN=<pin_id> MEDIADL_LIVE_X_URL=<x_url> uv run pytest -m live
```

They are not run in CI. CI runs lint and the offline suite on Python 3.11,
3.12, and 3.13, and builds the package.

## Legal and responsible use

`mediadl` is a download tool. It does not give you rights to any media.

- Download only media you own, have permission to download, or are otherwise
  legally allowed to save. Platform terms of service and local law still
  apply. Do not redistribute other people's work.
- `mediadl` is not affiliated with, endorsed by, or sponsored by Pinterest,
  X Corp., or any other supported site. Platform names are used only to
  identify the services the tool can read. No platform logos or brand assets
  are included. Pinterest and X are trademarks of their respective owners.
  `mediadl` has no telemetry and does not collect or transmit usage data.
- The Pinterest path uses the undocumented PinResource endpoint that
  Pinterest's web client calls. It is not a documented public API. Automated
  access and browser-compatible request headers may violate Pinterest's terms
  of service; the endpoint may change, rate-limit, or block requests at any
  time. The headers exist only for compatibility: they are not authentication
  and do not bypass access controls.
- The tool does not implement DRM circumvention, paywall bypass, or
  access-control bypass. Whether a URL can be downloaded depends on the site,
  your account, and yt-dlp's extractor. Nothing here is a promise that a
  particular download is permitted.
- `--cookies-from-browser` reads cookies from a browser profile on your
  machine. They are used only for requests to the site being accessed and are
  not sent to the author or any unrelated service. Using cookies may violate a
  site's terms of service; you accept that risk. Do not share cookie files or
  browser profiles.
- Respect rate limits and other people's bandwidth. The tool downloads one URL
  at a time, and a board download processes the entries in that board. Do not
  use it for bulk scraping or to evade limits.
- This is not legal advice. If you are unsure whether you may download
  something, ask the rights holder or a lawyer.

## Third-party components

| Component | License | Upstream |
|---|---|---|
| [httpx](https://github.com/encode/httpx) | BSD-3-Clause | <https://github.com/encode/httpx> |
| [rich](https://github.com/Textualize/rich) | MIT | <https://github.com/Textualize/rich> |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | Unlicense | <https://github.com/yt-dlp/yt-dlp> |
| [pytest](https://github.com/pytest-dev/pytest) (dev) | MIT | <https://github.com/pytest-dev/pytest> |
| [ruff](https://github.com/astral-sh/ruff) (dev) | MIT | <https://github.com/astral-sh/ruff> |
| [hatchling](https://github.com/pypa/hatch) (build) | MIT | <https://github.com/pypa/hatch> |
| ffmpeg (optional, external) | LGPL-2.1-or-later, or GPL-2.0-or-later when built with GPL components | <https://ffmpeg.org/legal.html> |

ffmpeg is not bundled with `mediadl` and is not installed by it; install it
separately if you need it. See [`THIRD_PARTY.md`](THIRD_PARTY.md) for notes on
runtime, development, and build-only dependencies.

## License

MIT. See [`LICENSE`](LICENSE). The software is provided as is, without
warranty.
