# Douyin source

`mediadl` reads Douyin videos through Douyin's public embed player. It does not
call the signed web detail API and does not reimplement Douyin's request
signing.

## Why not the web detail API

`https://www.douyin.com/aweme/v1/web/aweme/detail/` is protected by Argus. A
request must carry a valid `_signature` and a `uifid` tied to the browser
session; unsigned requests answer `403 Forbidden`. Those values are generated
by obfuscated JavaScript and change over time, so a small downloader cannot
reliably keep up with them. Reimplementing the signature would also mean adding
a bundler or a browser-automation dependency just to compute a request header.

The embed player avoids that entirely. It is served by `open.douyin.com`, is
meant to be embedded in third-party pages, and exposes a plain MP4 URL in its
DOM once the player has started.

## URL forms

The source accepts these inputs:

- `https://www.douyin.com/video/<aweme id>`
- `https://www.douyin.com/note/<aweme id>` (image-post canonical form; it is
  still routed through the embed player so image posts can be rejected cleanly)
- `https://www.douyin.com/share/video/<aweme id>`
- `https://m.douyin.com/share/video/<aweme id>`
- any `douyin.com` or `iesdouyin.com` URL with a `modal_id`, `vid`, `item_id`,
  or `aweme_id` query parameter (`modal_id` wins over `vid`)
- `https://v.douyin.com/<short code>/` short links, which are resolved with
  HTTP redirects first
- a bare numeric aweme id (18–20 digits, matching current and older ids)

URLs without a single video id (profiles, feeds, search pages) fall back to
yt-dlp with the original URL; profile expansion therefore depends on yt-dlp's
Douyin extractor and usually needs cookies.

## How the embed path works

1. The aweme id is extracted from the URL.
2. `find_chrome()` looks for a Chrome-compatible browser (see below).
3. Chrome renders
   `https://open.douyin.com/player/video?vid=<aweme id>&autoplay=1` with
   `--headless=new --dump-dom` and a 20-second virtual time budget.
4. The DOM is parsed with the standard library:

   ```html
   <video src="//v11-weba.douyinvod.com/...mime_type=video_mp4..."></video>
   <div class="video-title">@creator</div>
   <div class="video-desc false">Post description</div>
   <div class="nickname">creator</div>
   <span class="time-duration">00:34</span>
   ```

   The protocol-relative URL gets an `https:` prefix, `&amp;` is unescaped, and
   the text fields are stripped of tags and unescaped.
5. The MP4 is downloaded directly with `Referer: https://open.douyin.com/` and a
   Chrome User-Agent. No cookies are needed for the embed player.

`<video src>` must contain `mime_type=video_mp4` or point at a `.mp4` path.
Image posts render a `<video>` element whose source is an MP3, and are reported
as `NoVideoError` instead of being downloaded as audio. An empty source, a `blob:` URL, or any other non-MP4
source is treated as an embed failure and falls back to yt-dlp. The parser
strips `<script>`, `<style>`, and HTML comments before scanning, and ignores
`data-src`/`data-class` decoys.

## Chrome discovery

The binary is chosen in this order:

1. `MEDIADL_CHROME`, if set.
2. `google-chrome`, `google-chrome-stable`, `chromium`, `chromium-browser`,
   `chrome`, `microsoft-edge`, `msedge`, or `brave-browser` on `PATH`.
3. The standard macOS application paths.
4. The standard Windows Program Files paths.

`HTTPS_PROXY` / `HTTP_PROXY` is passed to Chrome as `--proxy-server`; `NO_PROXY`
is not translated. Chrome runs with `--no-sandbox` only when the current user is
root (common in containers).

## yt-dlp fallback

If Chrome is missing, or the embed player fails to render (timeout, non-zero
exit, empty DOM), the source falls back to `YtDlpSource` on the resolved or
original URL, retrying the canonical `/video/<id>` URL when yt-dlp reports the
original as unsupported. The resulting `Pin.raw["_mediadl_resolver"]` is
`"yt-dlp"`, and
`download_slot` delegates to yt-dlp as well. yt-dlp's Douyin extractor often
needs fresh cookies; when both paths fail, the error tells you to install
Chrome/Chromium or pass `--cookies-from-browser`.

## Limitations

- **Chrome or Chromium is required for the primary path.** yt-dlp is only a
  fallback and may be blocked without cookies.
- **Image carousel posts are not supported.** Their embed source is an MP3, not
  an MP4. If the player exposes no source at all, the yt-dlp fallback runs.
- **One video per URL.** Douyin photo carousels and live streams are not
  expanded into multiple slots; profile URLs fall back to yt-dlp, whose
  expansion depends on its extractor.
- **Douyin can change the embed page.** The parser targets the current DOM
  classes (`video-desc`, `video-title`, `nickname`, `time-duration`) and the
  `mime_type=video_mp4` marker or `.mp4` path. If Douyin changes them, update
  `parse_embed_dom` and the fixtures together.
- **Headless rendering has a fixed budget.** The player gets 20 seconds of
  virtual time and the process is killed after 60 seconds. A slow network or a
  blocked region can push the player into the yt-dlp fallback.
- **Output is a single MP4.** The embed player exposes one rendition, so
  `--quality` does not choose among multiple resolutions.
