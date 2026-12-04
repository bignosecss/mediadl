# Third-party components

`mediadl` is distributed under the MIT license. It depends on the projects
below; each remains under its own license. Transitive dependencies are resolved
by the Python package manager and keep their own licenses as well.

## Runtime dependencies

| Component | License | Upstream | Used for |
|---|---|---|---|
| [httpx](https://github.com/encode/httpx) | BSD-3-Clause | <https://github.com/encode/httpx/blob/master/LICENSE.md> | PinResource requests and direct Pinimg downloads |
| [rich](https://github.com/Textualize/rich) | MIT | <https://github.com/Textualize/rich/blob/master/LICENSE> | Terminal output and tables |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | Unlicense | <https://github.com/yt-dlp/yt-dlp/blob/master/LICENSE> | Generic site extraction, X/Twitter, Pinterest boards and fallbacks |
| Python 3.11+ | PSF-2.0 | <https://docs.python.org/3/license.html> | Runtime interpreter |

## Development dependencies

These are not required at runtime.

| Component | License | Upstream |
|---|---|---|
| [pytest](https://github.com/pytest-dev/pytest) | MIT | <https://github.com/pytest-dev/pytest/blob/main/LICENSE> |
| [ruff](https://github.com/astral-sh/ruff) | MIT | <https://github.com/astral-sh/ruff/blob/main/LICENSE> |

## Build dependency

| Component | License | Upstream |
|---|---|---|
| [hatchling](https://github.com/pypa/hatch) | MIT | <https://github.com/pypa/hatch/blob/master/LICENSE.txt> |

## External programs

| Program | License | Notes |
|---|---|---|
| [ffmpeg](https://ffmpeg.org/) | LGPL-2.1-or-later by default; GPL-2.0-or-later when built with GPL components | Optional. Not bundled with `mediadl` and not installed by it. yt-dlp invokes it for HLS remuxing and for merging separate video and audio streams. The exact license depends on how the local ffmpeg build was configured; see <https://ffmpeg.org/legal.html>. |

## Notes

- `mediadl` does not include platform logos, brand assets, or copied platform
  code.
- Pinterest and X are named only to describe the services the tool can read.
  `mediadl` is not affiliated with or endorsed by either company. Pinterest and
  X are trademarks of their respective owners.
- The PinResource endpoint is an undocumented endpoint used by Pinterest's web
  client. It is called directly over HTTP; no Pinterest SDK or client library is
  distributed with this project.
