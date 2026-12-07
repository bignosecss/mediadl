"""Fail when the documentation drifts from the code it describes.

Each test parses a mechanical part of the docs (Markdown tables, fenced JSON,
inline code, or a documented list) and compares it with an importable constant,
signature, or CLI behaviour. Nothing here touches the network.
"""

from __future__ import annotations

import inspect
import json
import re
import tomllib
from pathlib import Path

from mediadl import __version__, cli
from mediadl.api import DEFAULT_HEADERS, PIN_RESOURCE_URL
from mediadl.download import RETRYABLE_STATUS
from mediadl.models import (
    CollectionResult,
    DownloadedFile,
    Pin,
    PinKind,
    PinResult,
    Slot,
)
from mediadl.parse import build_filename, parse_media_list
from mediadl.sources import resolve
from mediadl.sources.base import DownloadOptions, Source
from mediadl.sources.douyin import (
    _AWEME_ID_RE,
    _CHROME_CANDIDATES,
    _QUERY_ID_KEYS,
    DOUYIN_DOMAINS,
    DOUYIN_REFERER,
    EMBED_PLAYER_URL,
    SHORT_HOST,
    DouyinSource,
    _is_mp4_source,
    dump_embed_dom,
)
from mediadl.sources.pinterest import PinterestSource
from mediadl.sources.ytdlp import YtDlpSource

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
README_ZH = ROOT / "README.zh-CN.md"
FIXTURES = ROOT / "tests" / "fixtures"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _pyproject() -> dict:
    return tomllib.loads(_read(ROOT / "pyproject.toml"))


def _doc_paths() -> list[Path]:
    return [
        README,
        README_ZH,
        ROOT / "SECURITY.md",
        ROOT / "THIRD_PARTY.md",
        *sorted((ROOT / "docs").glob("*.md")),
        FIXTURES / "README.md",
    ]


def _table_after(text: str, matcher) -> list[list[str]]:
    """Return the first Markdown table after the line matched by *matcher*."""
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if matcher(line))
    except StopIteration:  # pragma: no cover - only on a malformed doc
        raise AssertionError("documentation table not found") from None
    index = start + 1
    while index < len(lines) and not lines[index].lstrip().startswith("|"):
        index += 1
    rows: list[list[str]] = []
    while index < len(lines) and lines[index].lstrip().startswith("|"):
        cells = [cell.strip() for cell in lines[index].strip().strip("|").split("|")]
        if not all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
            rows.append(cells)
        index += 1
    return rows


def _heading(heading: str):
    return lambda line: line.strip() == heading


def _json_blocks(text: str) -> list[str]:
    return re.findall(r"```json\n(.*?)\n```", text, re.S)


def _option_strings(readme: Path) -> set[str]:
    heading = "## Options" if readme == README else "## 参数"
    rows = _table_after(_read(readme), _heading(heading))[1:]
    found: set[str] = set()
    for row in rows:
        found.update(re.findall(r"--[a-z][a-z0-9-]*", row[0]))
    found.discard("--help")
    return found


def _documented_defaults(readme: Path) -> dict[str, str]:
    heading = "## Options" if readme == README else "## 参数"
    rows = _table_after(_read(readme), _heading(heading))[1:]
    defaults: dict[str, str] = {}
    for row in rows:
        options = re.findall(r"--[a-z][a-z0-9-]*", row[0])
        if len(options) == 1 and len(row) > 1:
            defaults[options[0]] = row[1].strip("`")
    return defaults


def _fixture_data(name: str) -> dict:
    payload = json.loads(_read(FIXTURES / name))
    return payload.get("resource_response", {}).get("data") or payload


def _normalized(name: str) -> str:
    return name.strip().lower().replace("_", "-")


def _first_column_names(text: str, heading: str) -> set[str]:
    rows = _table_after(text, _heading(heading))[1:]
    names: set[str] = set()
    for row in rows:
        cell = row[0]
        link = re.search(r"\[([^\]]+)\]", cell)
        names.add(_normalized(link.group(1) if link else re.split(r"[\s(（]", cell, maxsplit=1)[0]))
    return names


def _spec_names(specs: list[str]) -> set[str]:
    return {_normalized(re.split(r"[<>=!~\[ ]", spec, maxsplit=1)[0]) for spec in specs}


def _runtime_dependency_names() -> set[str]:
    return _spec_names(_pyproject()["project"].get("dependencies", []))


def _dev_dependency_names() -> set[str]:
    specs = [spec for group in _pyproject().get("dependency-groups", {}).values() for spec in group]
    return _spec_names(specs)


def _build_dependency_names() -> set[str]:
    return _spec_names(_pyproject()["build-system"]["requires"])


def _project_dependency_names() -> set[str]:
    return _runtime_dependency_names() | _dev_dependency_names() | _build_dependency_names()


# --- CLI surface -----------------------------------------------------------


def test_options_table_matches_parser() -> None:
    parser = cli.build_parser()
    parser_options = {option for action in parser._actions for option in action.option_strings}
    parser_options -= {"-h", "--help"}
    for readme in (README, README_ZH):
        assert _option_strings(readme) == parser_options, readme.name


def test_documented_option_defaults_match_parser() -> None:
    parser = cli.build_parser()
    actions = {option: action for action in parser._actions for option in action.option_strings}
    for readme in (README, README_ZH):
        defaults = _documented_defaults(readme)
        for option in ("--out", "--quality", "--retries"):
            assert defaults[option] == str(actions[option].default), (readme.name, option)


def test_documented_positional_url_matches_parser() -> None:
    positionals = [action for action in cli.build_parser()._actions if not action.option_strings]
    assert [action.dest for action in positionals] == ["url"]
    for readme in (README, README_ZH):
        heading = "## Options" if readme == README else "## 参数"
        first = _table_after(_read(readme), _heading(heading))[1]
        assert first[0].strip("`") == "URL"


def test_entry_point_and_program_name_match_docs() -> None:
    assert _pyproject()["project"]["scripts"] == {"mdl": "mediadl.cli:main"}
    assert cli.build_parser().prog == "mdl"
    for readme in (README, README_ZH):
        assert "uv run mdl --help" in _read(readme)


def test_readme_install_url_matches_project_urls() -> None:
    homepage = _pyproject()["project"]["urls"]["Homepage"]
    for readme in (README, README_ZH):
        install = re.search(r"git\+(\S+)", _read(readme))
        assert install is not None
        assert install.group(1) == homepage


def test_documented_exit_codes_match_cli_behaviour(monkeypatch) -> None:
    for readme in (README, README_ZH):
        heading = "### Retries and exit codes" if readme == README else "### 重试与退出码"
        rows = _table_after(_read(readme), _heading(heading))[1:]
        codes = {int(row[0].strip("`")) for row in rows}
        assert codes == {0, 1, 2, 130}, readme.name

    assert cli.main(["--quality", "0", "https://example.com/v"]) == 2
    assert cli.main(["--slot", "-1", "https://example.com/v"]) == 2
    assert cli.main(["ftp://example.com/v"]) == 2

    def interrupt(self) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli.App, "run", interrupt)
    assert cli.main(["https://example.com/v"]) == 130

    def explode(self) -> int:
        raise RuntimeError("boom")

    monkeypatch.setattr(cli.App, "run", explode)
    assert cli.main(["https://example.com/v"]) == 1


def test_testing_commands_match_ci() -> None:
    ci = _read(ROOT / ".github" / "workflows" / "ci.yml")
    for command in ("ruff check .", "ruff format --check .", "pytest"):
        assert command in ci
    matrix = re.search(r"python: \[(.*?)\]", ci)
    assert matrix is not None
    versions = set(re.findall(r'"(\d+\.\d+)"', matrix.group(1)))
    for readme in (README, README_ZH):
        text = _read(readme)
        assert "uv run pytest" in text
        assert "uv run ruff check ." in text
        assert "uv run ruff format --check ." in text
        testing = text.split("## Testing", 1)[-1].split("\n## ", 1)[0]
        if readme == README_ZH:
            testing = text.split("## 测试", 1)[-1].split("\n## ", 1)[0]
        assert set(re.findall(r"\b3\.\d+\b", testing)) == versions


# --- Files, versions, dependencies ----------------------------------------


def test_documented_repo_paths_exist() -> None:
    links = re.compile(r"\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
    inline = re.compile(r"`((?:src|tests|docs)/[A-Za-z0-9_./-]+)`")
    missing: list[tuple[str, str]] = []
    for doc in _doc_paths():
        text = _read(doc)
        for raw in links.findall(text):
            target = raw.split("#", 1)[0]
            if not target or "://" in target or target.startswith(("mailto:", "#")):
                continue
            if not (doc.parent / target).exists():
                missing.append((doc.relative_to(ROOT).as_posix(), raw))
        for raw in inline.findall(text):
            if not (ROOT / raw.rstrip(".,:;")).exists():
                missing.append((doc.relative_to(ROOT).as_posix(), raw))
    assert not missing, missing


def test_version_claims_match_package() -> None:
    version = _pyproject()["project"]["version"]
    assert __version__ == version
    for readme in (README, README_ZH):
        payload = json.loads(_json_blocks(_read(readme))[0])
        assert payload["tool"]["version"] == version
    major_minor = ".".join(version.split(".")[:2])
    assert f"| {major_minor}.x | yes |" in _read(ROOT / "SECURITY.md")


def test_python_version_claims_match_pyproject() -> None:
    requires = _pyproject()["project"]["requires-python"]
    version = requires.lstrip(">=<~ ")
    assert version == "3.11"
    for readme in (README, README_ZH):
        assert f"Python {version}" in _read(readme)
    assert f"Python {version}+" in _read(ROOT / "THIRD_PARTY.md")


def test_dependency_tables_match_pyproject() -> None:
    expected = _project_dependency_names()
    for readme in (README, README_ZH):
        heading = "## Third-party components" if readme == README else "## 第三方组件"
        assert _first_column_names(_read(readme), heading) == expected | {"ffmpeg"}

    third_party = _read(ROOT / "THIRD_PARTY.md")
    assert _first_column_names(third_party, "## Runtime dependencies") == (
        _runtime_dependency_names() | {"python"}
    )
    assert _first_column_names(third_party, "## Development dependencies") == (
        _dev_dependency_names()
    )
    assert _first_column_names(third_party, "## Build dependency") == (_build_dependency_names())


# --- Models and output -----------------------------------------------------


def test_source_protocol_members_match_docs() -> None:
    actual = set(getattr(Source, "__annotations__", {}))
    actual |= {
        name for name, value in vars(Source).items() if not name.startswith("_") and callable(value)
    }
    assert actual == {"name", "matches", "is_collection", "fetch", "download_slot", "close"}
    for readme, marker in (
        (README, "implement the `Source` protocol in"),
        (README_ZH, "里的 `Source` 协议"),
    ):
        block = _read(readme).split(marker, 1)[1].split("\n\n", 1)[0]
        documented = set(re.findall(r"`([a-z][a-z0-9_]*)`", block))
        assert documented == actual, readme.name


def test_documented_resolution_order_matches_registry() -> None:
    assert isinstance(resolve("https://www.pinterest.com/pin/1/"), PinterestSource)
    assert isinstance(resolve("https://www.douyin.com/video/123456789012345678"), DouyinSource)
    assert isinstance(resolve("https://example.com/video"), YtDlpSource)
    for readme in (README, README_ZH):
        text = _read(readme)
        order = [text.index(name) for name in ("PinterestSource", "DouyinSource", "YtDlpSource")]
        assert order == sorted(order), readme.name


def test_document_filename_template_matches_builder() -> None:
    assert build_filename("123", 7, "Example Slug") == "123_slot07_example-slug.mp4"
    assert build_filename("123", 0, None) == "123_slot00_video00.mp4"
    board_template = "%(id)s_%(title).80s.%(ext)s"
    assert board_template in _read(ROOT / "src" / "mediadl" / "download.py")
    for readme in (README, README_ZH):
        text = _read(readme)
        assert "<source_id>_slot<NN>_<slug>.<ext>" in text
        assert board_template in text


def test_manifest_example_matches_models() -> None:
    pin = Pin(pin_id="1", source_url="https://example.com/1", kind=PinKind.VIDEO)
    result = PinResult(
        pin=pin,
        output_dir=Path("out"),
        files=[],
        skipped=[],
        failures=[],
        manifest_path=Path("out/manifest.json"),
        fetched_at="2026-01-01T00:00:00Z",
    )
    expected = set(result.to_dict()) | {"source_url", "source", "tool"}
    expected_file = set(
        DownloadedFile(
            slot=0,
            filename="f.mp4",
            path=Path("f.mp4"),
            size_bytes=1,
            sha256="0" * 64,
        ).to_dict()
    )
    for readme in (README, README_ZH):
        payload = json.loads(_json_blocks(_read(readme))[0])
        assert set(payload) == expected, readme.name
        assert set(payload["files"][0]) == expected_file, readme.name
        assert set(payload["source"]) == {"provider", "extractor", "url", "entries"}
        assert payload["tool"] == {"name": "mediadl", "version": __version__}


def test_collection_manifest_claim_matches_model() -> None:
    result = CollectionResult(
        source_url="https://example.com/board",
        title="board",
        collection_dir=Path("out/board"),
        files=[],
        failures=[],
        manifest_path=None,
        fetched_at="2026-01-01T00:00:00Z",
    )
    payload = result.to_dict()
    assert payload["kind"] == "collection"
    assert "tool" not in payload
    assert '`kind: "collection"`' in _read(README)


# --- Douyin ----------------------------------------------------------------


def test_documented_env_vars_match_code() -> None:
    pattern = re.compile(r"\bMEDIADL_[A-Z0-9_]+\b")
    documented = {name for doc in _doc_paths() for name in pattern.findall(_read(doc))}
    code_files = [
        *sorted((ROOT / "src").rglob("*.py")),
        *sorted((ROOT / "tests").glob("*.py")),
    ]
    used = {
        name
        for path in code_files
        if path.name != Path(__file__).name
        for name in pattern.findall(_read(path))
    }
    assert documented == used


def test_proxy_env_docs_match_code() -> None:
    docs = _read(ROOT / "docs" / "douyin.md")
    source = _read(ROOT / "src" / "mediadl" / "sources" / "douyin.py")
    for name in ("HTTPS_PROXY", "HTTP_PROXY"):
        assert name in docs and name in source
    assert "NO_PROXY" in docs and "NO_PROXY" not in source


def test_douyin_url_forms_match_source() -> None:
    text = _read(ROOT / "docs" / "douyin.md")
    assert SHORT_HOST in text
    for domain in DOUYIN_DOMAINS:
        assert f"`{domain}`" in text
    match = re.search(
        r"any `douyin\.com` or `iesdouyin\.com` URL with a (.+?) query parameter",
        text,
        re.S,
    )
    assert match is not None
    assert tuple(re.findall(r"`([a-z_]+)`", match.group(1))) == _QUERY_ID_KEYS
    digits = re.search(r"\((\d+)[–-](\d+) digits", text)
    assert digits is not None
    assert f"{{{digits.group(1)},{digits.group(2)}}}" in _AWEME_ID_RE.pattern
    assert EMBED_PLAYER_URL.format(aweme_id="<aweme id>") in text
    assert DOUYIN_REFERER in text


def test_chrome_discovery_list_matches_source() -> None:
    text = _read(ROOT / "docs" / "douyin.md")
    match = re.search(r"`google-chrome`.*?`PATH`", text, re.S)
    assert match is not None
    documented = tuple(re.findall(r"`([a-z0-9-]+)`", match.group(0)))
    assert documented == _CHROME_CANDIDATES


def test_douyin_render_budget_matches_source() -> None:
    text = _read(ROOT / "docs" / "douyin.md")
    assert "20-second" in text and "60 seconds" in text
    source = _read(ROOT / "src" / "mediadl" / "sources" / "douyin.py")
    assert '"--virtual-time-budget=20000"' in source
    assert inspect.signature(dump_embed_dom).parameters["timeout"].default == 60.0


def test_douyin_dom_contract_matches_parser() -> None:
    text = _read(ROOT / "docs" / "douyin.md")
    source = _read(ROOT / "src" / "mediadl" / "sources" / "douyin.py")
    documented = set(re.findall(r"`(video-desc|video-title|nickname|time-duration)`", text))
    used = set(re.findall(r'_element_text\(dom, "([^"]+)"\)', source))
    assert documented == used == {"video-desc", "video-title", "nickname", "time-duration"}
    assert "mime_type=video_mp4" in text and "mime_type=video_mp4" in source
    assert _is_mp4_source("https://example.com/v?mime_type=video_mp4")
    assert _is_mp4_source("https://example.com/v.mp4")
    assert not _is_mp4_source("https://example.com/v.mp3")


# --- Pinterest -------------------------------------------------------------


def test_pinterest_docs_match_client() -> None:
    docs = _read(ROOT / "docs" / "pinterest-carousel.md")
    dependency = next(
        spec for spec in _pyproject()["project"]["dependencies"] if spec.startswith("yt-dlp>=")
    )
    minimum = dependency.split(">=", 1)[1]
    assert f"`{minimum}`" in docs
    assert f"GET {PIN_RESOURCE_URL}?data=" in docs

    api_source = _read(ROOT / "src" / "mediadl" / "api.py")
    field_set_key = re.search(r'"field_set_key": "([^"]+)"', api_source)
    assert field_set_key is not None
    assert f'"field_set_key":"{field_set_key.group(1)}"' in docs

    for header in ("User-Agent", "Accept", "X-Pinterest-PWS-Handler"):
        assert f"`{header}`" in docs
        assert header in DEFAULT_HEADERS

    retry = re.search(r"HTTP ([\d/]+) and\s+([\d/]+)", _read(README), re.S)
    assert retry is not None
    documented = {int(code) for part in retry.groups() for code in part.split("/") if code}
    assert documented == RETRYABLE_STATUS
    assert "default 5 attempts" in docs and "capped at 30s" in docs
    assert "30.0" in api_source
    assert "30.0" in _read(ROOT / "src" / "mediadl" / "download.py")


def test_pinterest_format_claims_match_code() -> None:
    assert DownloadOptions().quality == 720
    assert inspect.signature(Slot.pick_format).parameters["quality"].default == 720

    hls = parse_media_list({"V_HLSV4": {"url": "https://example.com/a.m3u8"}})
    assert hls[0].is_hls
    direct = parse_media_list({"V_720P": {"url": "https://example.com/a.mp4"}})
    assert not direct[0].is_hls

    duplicate = parse_media_list(
        {
            "V_HLSV4": {"url": "https://example.com/a.m3u8"},
            "V_HLSV3_MOBILE": {"url": "https://example.com/a.m3u8"},
        }
    )
    assert len(duplicate) == 1
    assert duplicate[0].format_id == "V_HLSV4"


# --- Fixtures --------------------------------------------------------------


def test_fixture_readme_matches_fixture_files() -> None:
    rows = _table_after(_read(FIXTURES / "README.md"), lambda line: line.startswith("| File |"))
    documented = {re.search(r"`([^`]+)`", row[0]).group(1) for row in rows}
    actual = {path.name for path in FIXTURES.iterdir() if path.name != "README.md"}
    assert documented == actual


def test_carousel_fixture_counts_match_readme() -> None:
    rows = _table_after(_read(FIXTURES / "README.md"), lambda line: line.startswith("| File |"))
    row = next(row for row in rows if "carousel_pin.json" in row[0])
    documented = tuple(int(number) for number in re.findall(r"\d+", row[1]))
    slots = _fixture_data("carousel_pin.json")["carousel_data"]["carousel_slots"]
    video = sum(1 for slot in slots if (slot.get("videos") or {}).get("video_list"))
    image = sum(
        1
        for slot in slots
        if not (slot.get("videos") or {}).get("video_list") and slot.get("images")
    )
    assert documented == (len(slots), video, image)


def test_story_multi_fixture_shape_matches_readme() -> None:
    rows = _table_after(_read(FIXTURES / "README.md"), lambda line: line.startswith("| File |"))
    row = next(row for row in rows if "story_multi_pin.json" in row[0])
    pages = _fixture_data("story_multi_pin.json")["story_pin_data"]["pages"]
    videos = sum(
        1
        for page in pages
        for block in page.get("blocks") or []
        if (block.get("video") or {}).get("video_list")
    )
    assert "multi-page" in row[1] and "one video block" in row[1]
    assert len(pages) >= 2 and videos == 1


def test_fixture_urls_use_example_hosts() -> None:
    allowed = {"example.com", "example.douyinvod.com", "example.douyinpic.com"}
    pattern = re.compile(r"(?:https?:)?//([A-Za-z0-9.-]+)")
    hosts = {
        host
        for path in FIXTURES.iterdir()
        if path.suffix in {".json", ".html"}
        for host in pattern.findall(_read(path))
    }
    assert {
        host for host in hosts if host not in allowed and not host.endswith(".example")
    } == set()


def test_fixture_sanitization_claims_hold() -> None:
    text = "".join(_read(path) for path in FIXTURES.iterdir() if path.suffix in {".json", ".html"})
    for placeholder in ("Example Creator", "example_user", "1234567890", "Example board"):
        assert placeholder in text


def test_pinterest_quality_default_matches_docs() -> None:
    docs = _read(ROOT / "docs" / "pinterest-carousel.md")
    match = re.search(r"`--quality` \(default (\d+)\)", docs)
    assert match is not None
    assert int(match.group(1)) == DownloadOptions().quality
