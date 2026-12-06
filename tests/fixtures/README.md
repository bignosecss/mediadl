# Test fixtures

These are structural `PinResource` samples used by the offline test suite. They
are based on responses recorded on 2026-11-16, but every third-party
identifier, URL, and free-text field has been replaced with synthesized
placeholder data. They are not a record of any real pin, account, board, or
media item.

| File | Shape under test |
|---|---|
| `carousel_pin.json` | `carousel_data` with 6 slots (5 video, 1 image) |
| `video_pin.json` | `videos.video_list` |
| `story_pin.json` | `story_pin_data.pages[].blocks[].video` |
| `story_multi_pin.json` | multi-page story with image-only pages around one video block |
| `embed_pin.json` | `embed.src` |
| `image_pin.json` | image-only pin |
| `not_found.json` | 404 error envelope |
| `empty_data.json` | `status: success` with `data: null` |
| `douyin_embed.html` | rendered Douyin embed player with an MP4 `src` and metadata classes |
| `douyin_embed_image.html` | rendered Douyin image post whose `<video>` points at an MP3 |

## Sanitization

- Pin, board, carousel, node, and video IDs are synthetic placeholder numbers.
- Uploader and board-owner names, usernames, and numeric IDs are
  `Example Creator`, `example_user`, and `1234567890`.
- Board names are `Example board`, and board URLs use the placeholder owner
  (`/example_user/example-board/`).
- Titles, descriptions, SEO descriptions, and story text are synthesized.
  The carousel description keeps a four-item numbered list because slug
  assignment depends on that list.
- Every link and media URL points at an example domain (`example.com`,
  `example.douyinvod.com`, or `example.douyinpic.com`). No Pinimg, Instagram,
  Vimeo, Douyin, or other third-party URL is retained.
- Ad and tracking fields, along with redundant image-size variants, were
  removed.
- The fixtures contain no cookies, tokens, or private account data.

If you re-record a fixture, run the same replacement pass before committing it.
Keep the structural fields that the parser and tests assert on; shortening or
renaming them will break the offline suite.
