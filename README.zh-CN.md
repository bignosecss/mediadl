# mediadl

[English](README.md) | [简体中文](README.zh-CN.md)

[![CI](https://github.com/bignosecss/mediadl/actions/workflows/ci.yml/badge.svg)](https://github.com/bignosecss/mediadl/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

`mdl` 是一个命令行媒体下载器。Pinterest 和抖音走专用路径；其他受支持的站点统一
交给 [yt-dlp](https://github.com/yt-dlp/yt-dlp)。

它只是一个轻量封装，不是某个平台的全功能客户端：给一个 URL，写出媒体文件和一份
JSON manifest。

## 功能

- 一个命令处理多个来源，自动选择对应的 source。
- 支持 Pinterest 视频 Pin、多页 carousel / story Pin、board 和嵌入视频。
- 支持抖音视频，通过无头 Chrome 渲染官方 embed 播放器，必要时回退到 yt-dlp。
- 支持 X/Twitter 推文，包括一条推文里有多个视频的情况。
- 支持任何 yt-dlp 能解析的其他站点。
- 可以只下载指定 slot；支持 JSON 输出和带文件大小、SHA-256 的 manifest。
- 网络临时失败时按指数退避重试。
- 需要登录的内容可以从浏览器读取 cookie。

## 支持的来源

| 来源 | 内容 | URL 示例 | 处理方式 |
|---|---|---|---|
| Pinterest | pin、carousel、story、board | `pinterest.com/pin/<pin_id>/`、`pin.it/<short>`、`pinterest.com/<user>/<board>/` | 专用 `PinterestSource`：Pinterest 网页客户端使用的未公开 PinResource 端点负责 Pin 元数据和 carousel/story 下载；board、嵌入视频和普通 Pin 下载走 yt-dlp |
| 抖音 | 视频作品 | `douyin.com/video/<aweme_id>`、`v.douyin.com/<short>`、`open.douyin.com/player/video?vid=<aweme_id>` | 专用 `DouyinSource`：用无头 Chrome 渲染官方 embed 播放器，下载 DOM 中暴露的 MP4；Chrome 不可用或渲染失败时回退到 yt-dlp |
| X/Twitter | 推文，包括多视频推文 | `x.com/<user>/status/<tweet_id>`、`twitter.com/<user>/status/<tweet_id>` | `YtDlpSource` |
| 其他站点 | 任何有 yt-dlp 提取器的内容 | 任意 `http(s)` URL | `YtDlpSource`；见 [yt-dlp supported sites](https://github.com/yt-dlp/yt-dlp/blob/master/supportedsites.md) |

Pinterest 部分只处理视频内容。carousel 里的纯图片页会记录为跳过；story 只按视频
block 编号，不含视频的 story 页不参与编号，也不会出现在 `skipped` 里。完全没有
视频的 Pin 会作为错误报告，不下载任何文件。

抖音部分只处理单个视频作品。图文 carousel 和直播暂不支持；图文作品的 embed 源是
MP3，会作为 `NoVideoError` 报告，而不会当音频保存。抖音主路径需要
Chrome 或 Chromium。

## 安装

项目尚未发布到 PyPI。可以用 [uv](https://docs.astral.sh/uv/) 从 Git 仓库安装：

```bash
uv tool install git+https://github.com/bignosecss/mediadl
```

或者在源码目录里工作：

```bash
git clone https://github.com/bignosecss/mediadl.git
cd mediadl
uv sync
uv run mdl --help
```

也可以把当前 checkout 装成全局命令：

```bash
uv tool install .
```

需要 Python 3.11 或更高版本。本机没有合适解释器时，`uv` 会自动下载一个。

### ffmpeg（可选）

`mdl` 不捆绑 ffmpeg。yt-dlp 在需要重封装 HLS、或把分离的视频流和音频流合并时
会调用它；如果下载的本来就是单个 MP4，则不需要。

macOS：

```bash
brew install ffmpeg
```

Debian/Ubuntu：

```bash
sudo apt install ffmpeg
```

Windows 可以从 [ffmpeg.org](https://ffmpeg.org/download.html) 或包管理器安装，
并确保 `ffmpeg` 在 `PATH` 里。用 `ffmpeg -version` 检查。

### Chrome 或 Chromium（用于抖音）

抖音主路径需要用 Chrome 兼容浏览器渲染官方 embed 播放器。`mdl` 会依次查找
`MEDIADL_CHROME`、`PATH` 里常见的 Chrome、Chromium、Edge、Brave 可执行文件，
以及 macOS 和 Windows 的标准安装位置。找不到浏览器时，抖音 URL 会回退到
yt-dlp；这个回退通常需要 cookie。

Pinterest、X/Twitter 和 yt-dlp 的其他站点不需要 Chrome。

## 快速开始

任意 yt-dlp 支持的站点：

```bash
mdl "https://vimeo.com/<video_id>" --out media
```

输出示例（节选）：

```text
✓ slot 00 12.3 MiB → <video_id>_slot00_example-title.mp4
1 file(s) · 12.3 MiB · media/<video_id>
manifest: media/<video_id>/manifest.json
```

Pinterest Pin：

```bash
mdl "https://www.pinterest.com/pin/<pin_id>/" --out media
```

Pinterest board：

```bash
mdl "https://www.pinterest.com/<board_owner>/<board>/" --out media
```

X/Twitter 推文：

```bash
mdl "https://x.com/<user>/status/<tweet_id>" --out media
```

抖音视频：

```bash
mdl "https://www.douyin.com/video/<aweme_id>" --out media
```

上面的命令都使用占位符。请换成你有权下载的 URL；先读
[法务与合规](#法务与合规)。

## 用法

### Pinterest

**普通视频 Pin。** 元数据通过 Pinterest 网页客户端使用的未公开 PinResource 端点
读取；文件由 yt-dlp 用 `bv*+ba/b` 格式选择器下载。如果 yt-dlp 失败，会回退到
PinResource 返回的 `video_list` 直链。

```bash
mdl "https://www.pinterest.com/pin/<pin_id>/" --out media
```

输出示例（节选）：

```text
✓ slot 00 17.6 MiB → <pin_id>_slot00_example-title.mp4
1 file(s) · 17.6 MiB · media/<pin_id>
manifest: media/<pin_id>/manifest.json
```

**Carousel Pin。** carousel 每页一个 slot，下标从 0 开始；视频页会被下载，纯图片
页会跳过。`--slot` 只处理其中一页：

```bash
mdl "https://www.pinterest.com/pin/<pin_id>/" --slot 1
```

不加 `--slot` 时会下载所有视频页。carousel 的纯图片页会出现在结果和 manifest 的
`skipped` 里；用 `--slot` 指向纯图片页会报错。这种情况下输出示例（节选）：

```text
✓ slot 00 546.4 KiB → <pin_id>_slot00_example-window.mp4
✓ slot 01 89.4 KiB → <pin_id>_slot01_example-text.mp4
Skipped: 2: image-only
2 file(s) · 635.8 KiB · media/<pin_id>
manifest: media/<pin_id>/manifest.json
```

这个示例是三页 carousel，其中两个视频、两个编号名；它不是测试套件里的 6-slot
fixture。

**Story Pin。** story 每个视频 block 一个 slot，按 block 顺序从 0 编号。不含视频
的 story 页不参与编号，也不出现在 `skipped` 里。`--slot` 使用的是视频 slot 序号，
不是页面序号。例如 `--slot 0` 选的是第一个视频 block，即使它位于 story 的第三页。

**Board。** board URL 交给 yt-dlp 的 `PinterestCollection` 提取器，文件写到
`media/<board-title>/`。board 不支持 `--slot`，传了会报错。部分条目失败会记入
`manifest.json` 的 `failures`，进程退出码为 1。yt-dlp 没有为某个条目产出内容时，
该条目会以 `unknown` 为 id 记入 `failures`，不会被静默丢弃；如果最终没有任何文件
也没有任何失败记录，命令会给出可读错误，而不是返回空的成功结果。摘要行类似：

```text
2 file(s) · 31.1 MiB · media/<board-title>
manifest: media/<board-title>/manifest.json
```

**嵌入视频。** Pin 内嵌第三方播放器（例如 Vimeo）时，把嵌入 URL 交给 yt-dlp。

### 抖音

抖音网页详情 API 需要 Argus 签名，未签名请求会返回 403。本项目不重写该签名，而是
用无头 Chrome 渲染抖音官方 embed 播放器：

```text
https://open.douyin.com/player/video?vid=<aweme_id>&autoplay=1
```

渲染后的 DOM 会暴露可播放的 MP4，下载时带上
`Referer: https://open.douyin.com/`。同一个 DOM 还提供描述、作者昵称和时长：

```bash
mdl "https://www.douyin.com/video/<aweme_id>" --out media
```

支持的 URL 形式包括 `/video/<id>`、`/note/<id>`、`/share/video/<id>`、查询参数
（`modal_id`、`vid`、`item_id`、`aweme_id`）、`v.douyin.com` 短链，以及纯
数字 aweme id。完整流程见 [`docs/douyin.md`](docs/douyin.md)。

Chrome 不可用或 embed 渲染失败时，会回退到 yt-dlp。没有单个视频 id 的 URL 也会
回退到 yt-dlp，因此主页展开取决于 yt-dlp。这个回退通常需要新的 cookie；必要时
使用 `--cookies-from-browser`。图文 carousel 不受支持：它的 embed 源是 MP3，
`mdl` 会给出明确的 `NoVideoError`，不会保存音频。embed 源为空、`blob:` 或非 MP4
时，会按 embed 失败处理，同样走 yt-dlp 回退。

### X/Twitter

X/Twitter 完全走 yt-dlp。单视频推文产生一个 slot；多视频推文会变成播放列表，
每个条目一个 slot：

```bash
mdl "https://x.com/<user>/status/<tweet_id>" --out media
```

输出示例（节选）：

```text
✓ slot 00 32.1 MiB → <tweet_id>_slot00_example-title.mp4
1 file(s) · 32.1 MiB · media/<tweet_id>
manifest: media/<tweet_id>/manifest.json
```

多视频推文可以用 `--slot` 只取一个。CLI 里的 slot 从 0 开始，内部会换算成
yt-dlp 从 1 开始的 `playlist_items`。站点的认证头、HLS/DASH 处理和音视频合并
都由 yt-dlp 负责。

### 其他站点

把任何 yt-dlp 能解析的 `http(s)` URL 传进来即可。通用 source 会用 yt-dlp 读取
元数据，把播放列表条目映射成 slot，再交给 yt-dlp 下载，不需要为每个站点写代码：

```bash
mdl "https://example.com/video/<id>" --out media
```

如果 yt-dlp 没有对应提取器，会得到 `Unsupported URL` 错误，退出码为 2。

### JSON 输出

`--json` 会把一个 JSON 对象写到 stdout。进度、重试提示和单行来源摘要都走
stderr，stdout 只保留机器可读内容：

```bash
mdl "https://www.pinterest.com/pin/<pin_id>/" --json > result.json
```

退出码仍然反映实际结果。`--json` 不会自动关闭 manifest；不需要 manifest 时请
另外传 `--no-manifest`。

### Cookie

内容需要登录时，用 `--cookies-from-browser`：

```bash
mdl "https://www.pinterest.com/pin/<pin_id>/" --cookies-from-browser chrome
mdl "https://x.com/<user>/status/<tweet_id>" --cookies-from-browser "chrome:Profile 1"
mdl "https://www.douyin.com/video/<aweme_id>" --cookies-from-browser chrome
```

参数是浏览器名，后面可以跟 profile。yt-dlp 支持常见浏览器（例如 `chrome`、
`firefox`、`safari`、`edge`），具体取决于 yt-dlp 版本和操作系统。

Pinterest 路径会在本机读取浏览器 cookie，只保留 Pinterest 和 Pinimg 域，再交给
API 客户端。通用 yt-dlp 路径则由 yt-dlp 自己读取浏览器 cookie，并按提取器的需要
使用。Chrome embed 播放器路径不使用 cookie（embed 页面是公开的），但抖音回退到
yt-dlp 时会把 cookie 交给 yt-dlp。cookie 只会发送给正在访问的站点，`mediadl`
不会把它发给作者或任何无关的服务。使用 cookie 可能违反平台服务条款，风险由使用者
承担。不要分享 cookie 文件或浏览器 profile。

### 重试与退出码

每个网络请求默认最多尝试 `--retries` 次（默认 5 次），按指数退避，大约
1s、2s、4s……上限 30s。会重试的情况包括连接重置、TLS EOF、HTTP
403/408/425/429，以及 500/502/503/504 和不完整的下载。yt-dlp 在下载时还会
执行自己的内部重试，因此实际网络尝试次数可能超过 `--retries`。404、内容不存在、
登录墙等不会无限重试。

| 退出码 | 含义 |
|---|---|
| `0` | 请求的文件全部写出 |
| `1` | 至少一个 slot 或条目下载失败，或出现未预期错误 |
| `2` | 读取元数据前或读取过程中出现可读错误：不支持的 URL、内容不存在/私有、参数错误，或重试后仍然失败 |
| `130` | 被 Ctrl-C 中断 |

## 参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `URL` | 必填 | Pinterest Pin/board URL、抖音视频 URL，或任何 yt-dlp 支持的 `http(s)` URL |
| `--out DIR` | `media` | 输出根目录。每个 Pin 或推文写到 `DIR/<source_id>/` |
| `--slot N` | 全部 slot | 只下载一个 carousel 页、story 视频 slot 或 playlist 条目，下标从 0 开始；board 不支持 |
| `--quality P` | `720` | Pinterest 直链 pinimg 格式的首选最大短边（carousel、story，以及普通 Pin 的 API 回退）；HLS 回退会在可用 HLS 格式间选择；抖音使用 embed 播放器提供的版本；不限制 yt-dlp 主路径 |
| `--json` | 关 | 把机器可读结果写到 stdout |
| `--manifest`、`--no-manifest` | 开 | 是否在文件旁边写 `manifest.json` |
| `--cookies-from-browser BROWSER[:PROFILE]` | 关 | 从已登录浏览器读取 cookie，供 Pinterest 请求、抖音的 yt-dlp 回退和其他 yt-dlp 站点使用，例如 `chrome`、`chrome:Profile 1` |
| `--retries N` | `5` | 每个网络请求的尝试次数，指数退避 |
| `--debug` | 关 | 未预期异常时打印 traceback |
| `--version` | | 打印版本并退出 |
| `-h`、`--help` | | 打印帮助并退出 |

`--quality` 只作用于 Pinterest 的直链 pinimg 格式：carousel、story，以及普通 Pin
的 `video_list` 回退。它不限制 yt-dlp 路径（普通 Pin、board、嵌入视频和其他站点）。
某个 slot 没有直链格式时会回退到 HLS；此时 `--quality` 在可用的 HLS 格式之间选择。
比较按短边而不是高度：Pinterest 会把竖版 720×900 标成 `V_720P`，只看高度会选错
档位。如果所有可用格式都高于请求值，会选择最小的那个；本工具无法凭空生成源站
没有的更高画质。

## 输出结构

```text
media/
└── <source_id>/
    ├── <source_id>_slot00_<slug>.<ext>
    ├── <source_id>_slot01_<slug>.<ext>
    ├── ...
    └── manifest.json
```

Pinterest Pin 和 X/Twitter 推文的 `<source_id>` 是 Pin ID 或推文 ID。board 下载
改用 board 标题的 slug：`media/<board-title>/`，文件命名沿用 yt-dlp 的
`%(id)s_%(title).80s.%(ext)s`。

Pin 和推文文件名为 `<source_id>_slot<NN>_<slug>.<ext>`。Pinterest 直链下载是
`.mp4`；由 yt-dlp 产出的文件会保留实际容器后缀（`.mp4`、`.webm`、`.mkv` 或
`.mov`），不会把 WebM / Matroska 改名成 `.mp4`。manifest 和终端输出都使用真实
文件名。

在 Windows 上，source ID 会被规范为单一安全路径段：Windows 非法字符和控制字符
替换为 `_`，去掉尾随的点和空格，保留设备名会加上 `_` 前缀。

- Pinterest 的 slug 来自 Pin 描述里的有序列表。列表条目少于视频页时（第一页是
  封面时很常见），会从后往前对齐。匹配不到名字的页先回退到自己的标题，再回退到
  `video<NN>`。
- yt-dlp 的 slot 用条目标题；单视频页面回退到页面标题。

### manifest.json

除非传 `--no-manifest`，每个输出目录都会有一份 `manifest.json`，在下载结束后
原子写入。节选示例：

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
      "sha256": "<64 位十六进制>",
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
  "tool": { "name": "mediadl", "version": "0.3.0" }
}
```

`method` 为 `direct` 表示从 Pinimg 直链下载，为 `yt-dlp` 表示文件由 yt-dlp
产出。`skipped` 的原因是 `image-only` 或 `no video`；`failures` 的条目形如
`{ "slot": <n>, "error": "<message>" }`。

Pin 或推文的 manifest 会把 `files[].path` 改写成相对输出目录的路径，并额外写入
`source` 和 `tool`。board 的 manifest 使用 `kind: "collection"`，包含
`failures`，但没有 `tool`。`--json` 输出同样的核心对象，没有这些 manifest
专用字段；它的 `files[].path` 是按 `--out` 构造出的路径。

manifest 会记录第三方元数据：上传者名称和用户名、board 名称和 URL、Pin 描述、
原帖链接。分享输出目录前请自行检查。`mediadl` 没有遥测；它只会为你给的 URL 以及
读取、下载该内容所需的端点发起网络请求。

## 工作方式

```text
URL
 │
 ├─ Pinterest 域 ─────> PinterestSource
 │                        ├─ board ───────────> yt-dlp PinterestCollection
 │                        ├─ pin ─────────────> PinResource 端点
 │                        │    ├─ carousel/story ──> Pinimg 直链下载
 │                        │    │                      （HLS 交给 yt-dlp）
 │                        │    ├─ 普通视频 ────────> yt-dlp，失败时回退 API 直链
 │                        │    └─ embed ───────────> yt-dlp
 │                        └─ 纯图片 / 无视频 ────> 报错
 │
 ├─ 抖音域 ───────────> DouyinSource
 │                        ├─ embed 播放器 ──> 无头 Chrome DOM ──> MP4 直链
 │                        │                      （图文作品 ──> NoVideoError）
 │                        └─ Chrome 缺失 / embed 失败 ──> yt-dlp 回退
 │
 └─ 其他 http(s) ──────> YtDlpSource ───────────> yt-dlp
```

各个 source 实现
[`src/mediadl/sources/base.py`](src/mediadl/sources/base.py) 里的 `Source` 协议：
`name`、`matches`、`is_collection`、`fetch`、`download_slot`、`close`。

[`src/mediadl/sources/registry.py`](src/mediadl/sources/registry.py) 按顺序解析
URL：`PinterestSource`、`DouyinSource`，最后是 `YtDlpSource`。专用 source 先
匹配，所以它们的 URL 会保留专用路径；剩下的 `http(s)` URL 交给 `YtDlpSource`。
没有 source 认领时抛出 `UnsupportedSourceError`。

Pinterest 路径在
[`src/mediadl/sources/pinterest.py`](src/mediadl/sources/pinterest.py) 和
[`src/mediadl/api.py`](src/mediadl/api.py)；PinResource 响应由
[`src/mediadl/parse.py`](src/mediadl/parse.py) 解析成共享的 `Pin` / `Slot`
模型。抖音 embed 播放器路径在
[`src/mediadl/sources/douyin.py`](src/mediadl/sources/douyin.py)；下载和 yt-dlp
封装在 [`src/mediadl/download.py`](src/mediadl/download.py)。CLI 在
[`src/mediadl/cli.py`](src/mediadl/cli.py)，负责组合 source 和处理输出；具体的
平台抓取、下载逻辑在 source 模块里。

### 新增平台

1. yt-dlp 已经支持的站点不需要改代码，`YtDlpSource` 会处理元数据和下载。
2. 需要自己的逻辑时，在 `src/mediadl/sources/` 下新增模块，实现 `Source` 协议：
   `fetch` 返回带 `Slot` 的 `Pin`，`download_slot` 返回 `SlotDownload`。
3. 在 `resolve()` 里把新 source 放到 `YtDlpSource` 前面，避免通用回退先认领 URL。
4. 用录制的响应和 mock 下载补充离线测试。

## 设计说明：为什么 carousel 需要 PinResource

在当前最低支持的 yt-dlp 版本中，Pinterest 提取器从两个位置取格式：普通视频 Pin 的
`data.videos.video_list`，以及 story Pin 的
`data.story_pin_data.pages[].blocks[].video.video_list`。它不读
`data.carousel_data.carousel_slots`。所以 carousel Pin 在 yt-dlp 看来是零格式，
会报：

```text
ERROR: [Pinterest] <pin_id>: No video formats found!
```

这些数据其实在 Pinterest 网页客户端使用的未公开 PinResource 响应里：

```text
data.carousel_data.carousel_slots[i].videos.video_list.<FORMAT_ID>
```

`mediadl` 读取这份数据，逐页下载最佳直链；只有 HLS 格式时才交给 yt-dlp。
story Pin 用同样的思路跨页处理，因为 yt-dlp 的 story 路径只会取一个
`video_list`。

请求结构、格式去重、重试行为和维护方式见
[`docs/pinterest-carousel.md`](docs/pinterest-carousel.md)（英文）。

## 已知限制与排查

- **私有或需要登录的内容。** 先在浏览器里登录对应站点，再传
  `--cookies-from-browser <browser>`。浏览器正在运行、使用非默认 profile、或
  cookie 存在系统钥匙串里时，读取可能失败。
- **抖音需要 Chrome 或 Chromium。** 主路径用无头 Chrome 兼容浏览器渲染抖音的
  embed 播放器。没有浏览器时会回退到 yt-dlp，而 yt-dlp 通常需要新的 cookie。
  可以用 `MEDIADL_CHROME` 指定具体二进制。embed 页面里的 DOM class 可能无预告
  变化；变化时需要同时更新解析器和 fixtures。
- **抖音图文作品和直播不受支持。** 图文 carousel 的 embed 源是 MP3，会抛出
  `NoVideoError`，不会当音频保存。一个 URL 最多产出一个视频 slot。
- **Pinterest 网络阻断。** 部分 IP 会被 Pinterest 间歇性重置 TLS，或收到
  403/429。请求会按退避重试；全部失败时会给出明确错误，而不是裸 traceback。
  稍后重试或更换网络可能有帮助。
- **画质上限。** `--quality` 在 Pinterest 提供的直链之间选择；没有直链时会回退
  到 HLS。如果某个 carousel 页只有 720p，`--quality 1080` 也变不出 1080p 文件。
- **ffmpeg。** HLS 重封装和分离音视频流需要 `PATH` 里有 ffmpeg。缺少时通常会
  在 yt-dlp 合并阶段报错。
- **Pinterest 改版。** PinResource 的字段名和 `field_set_key` 可能无预告变化。
  解析器由合成的 fixtures 覆盖；响应结构变化时，需要同时更新 fixtures 和解析器。
- **Board。** board 不支持 `--slot`。board 下载是播放列表：部分条目可能被
  yt-dlp 跳过，失败会写入 manifest。
- **不支持的 URL。** 非 HTTP 输入或 yt-dlp 不认识的站点会得到
  `Unsupported URL` 错误，退出码为 2。

## 测试

默认测试全部离线，使用 `tests/fixtures/` 里合成的 Pinterest 响应样本和 mock 下载：

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

需要联网的测试是可选的，目标从环境变量读取；变量未设置时对应测试会跳过：

```bash
MEDIADL_LIVE_PIN=<pin_id> MEDIADL_LIVE_X_URL=<x_url> \
MEDIADL_LIVE_DOUYIN_URL=<douyin_url> uv run pytest -m live
```

抖音的 live 测试在未安装 Chrome/Chromium 时也会跳过。CI 不运行这些测试。CI 在
Python 3.11、3.12、3.13 上跑 lint 和离线测试，并构建发行包。

## 法务与合规

`mediadl` 只是一个下载工具，不授予你对任何媒体的权利。

- 只下载你拥有版权、已获得授权、或法律允许保存的内容。平台服务条款和当地法律
  仍然适用。不要重新分发他人的作品。
- `mediadl` 与 Pinterest、X Corp. 或任何被支持的站点没有关联，也未获其背书或
  赞助。平台名称只用于客观指称本工具能读取的服务；项目不包含平台 logo 或品牌
  素材。Pinterest 和 X 是其各自所有者的商标。`mediadl` 没有遥测，不收集也不
  传输使用数据。
- Pinterest 路径使用 Pinterest 网页客户端调用的未公开 PinResource 端点。它不是
  有文档的公开 API。自动化访问和浏览器兼容的请求头可能违反 Pinterest 的服务
  条款；该端点可能随时变更、限流或封禁请求。这些请求头只用于兼容，不是认证，
  也不绕过访问控制。
- 抖音路径在本机无头浏览器里渲染抖音公开的 embed 播放器，并下载播放器暴露的
  MP4。它不逆向抖音的请求签名；它使用抖音公开的 embed 播放器。embed 页面未公开，
  可能变化或限制自动化访问。
- 本工具不实现 DRM 绕过，不破解付费墙，也不绕过访问控制。某个 URL 能否下载，
  取决于站点、你的账号和 yt-dlp 的提取器。这不表示任何具体下载行为一定合法。
- `--cookies-from-browser` 只在本机读取浏览器 profile 里的 cookie，并且只用于
  对正在访问的站点发起请求；不会发给作者或任何无关服务。使用 cookie 可能违反
  平台服务条款，风险由使用者承担。不要分享 cookie 文件或浏览器 profile。
- 请尊重速率限制和他人的带宽。本工具一次处理一个 URL；board 下载只处理该 board
  内的条目。不要用于批量抓取或规避限制。
- 以上不是法律意见。不确定是否有权下载时，请询问权利人或其他专业人士。

## 第三方组件

| 组件 | 许可证 | 上游 |
|---|---|---|
| [httpx](https://github.com/encode/httpx) | BSD-3-Clause | <https://github.com/encode/httpx> |
| [rich](https://github.com/Textualize/rich) | MIT | <https://github.com/Textualize/rich> |
| [yt-dlp](https://github.com/yt-dlp/yt-dlp) | Unlicense | <https://github.com/yt-dlp/yt-dlp> |
| [pytest](https://github.com/pytest-dev/pytest)（开发） | MIT | <https://github.com/pytest-dev/pytest> |
| [ruff](https://github.com/astral-sh/ruff)（开发） | MIT | <https://github.com/astral-sh/ruff> |
| [hatchling](https://github.com/pypa/hatch)（构建） | MIT | <https://github.com/pypa/hatch> |
| ffmpeg（可选、外部） | 默认 LGPL-2.1-or-later；含 GPL 组件构建时为 GPL-2.0-or-later | <https://ffmpeg.org/legal.html> |

ffmpeg 不随 `mediadl` 分发，也不会由它安装；需要时请自行安装。运行时、开发和
构建依赖的更多说明见 [`THIRD_PARTY.md`](THIRD_PARTY.md)。

## 许可证

MIT，见 [`LICENSE`](LICENSE)。软件按现状提供，不附带任何担保。
