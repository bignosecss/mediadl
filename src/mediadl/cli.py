"""Command line interface for mdl (the mediadl package)."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.table import Table

from . import __version__
from .api import PinterestAPI, load_pinterest_cookies
from .download import download_collection, sha256_file, write_manifest
from .models import (
    CollectionResult,
    DownloadedFile,
    MediaDLError,
    NoVideoError,
    Pin,
    PinResult,
    Slot,
)
from .parse import build_filename, safe_path_component, slugify
from .sources import (
    DownloadOptions,
    FetchOptions,
    SlotDownload,
    Source,
    resolve,
)


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mdl",
        description=(
            "mediadl downloads media from Pinterest, Douyin, and any site yt-dlp "
            "supports, including X/Twitter. Pinterest pins, carousels, stories, and "
            "boards have a dedicated path; Douyin videos use the embed player rendered "
            "in headless Chrome; other URLs go through yt-dlp."
        ),
    )
    parser.add_argument(
        "url",
        help="Pinterest pin/board URL, Douyin video URL, or any http(s) URL yt-dlp supports",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("media"),
        metavar="DIR",
        help="output directory (default: media)",
    )
    parser.add_argument(
        "--slot",
        type=int,
        default=None,
        metavar="N",
        help=("only download this 0-based carousel page, story video slot, or playlist item"),
    )
    parser.add_argument(
        "--quality",
        type=int,
        default=720,
        metavar="P",
        help=(
            "preferred maximum short side for Pinterest direct pinimg renditions "
            "(default: 720; HLS fallback selects among available HLS renditions; "
            "Douyin uses the embed player's rendition; yt-dlp's main path is not capped)"
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="print a machine-readable result to stdout",
    )
    parser.add_argument(
        "--manifest",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="write manifest.json next to the files (default: on)",
    )
    parser.add_argument(
        "--cookies-from-browser",
        metavar="BROWSER[:PROFILE]",
        help=(
            "read cookies from a logged-in browser for Pinterest requests, the "
            "Douyin yt-dlp fallback, and other yt-dlp sites, e.g. chrome"
        ),
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=5,
        metavar="N",
        help="attempts per network request (default: 5)",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="show a traceback for unexpected failures",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


class App:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.error_console = Console(stderr=True)
        self.console = Console(stderr=args.json)
        self.fetched_at = utc_now()

    def _on_retry(self, attempt: int, total: int, reason: str, delay: float) -> None:
        self.console.print(f"[yellow]retry {attempt}/{total} in {delay:.1f}s:[/yellow] {reason}")

    def _note(self, message: str) -> None:
        self.console.print(f"[dim]{message}[/dim]")

    def _summary(self, provider: str | None, extractor: str | None, entries: int, url: str) -> None:
        self.error_console.print(
            f"[dim]provider={provider or '-'} extractor={extractor or '-'} "
            f"entries={entries} source={url}[/dim]"
        )

    def _make_api(self) -> PinterestAPI:
        cookies = None
        if self.args.cookies_from_browser:
            cookies = load_pinterest_cookies(self.args.cookies_from_browser)
        return PinterestAPI(
            retries=self.args.retries,
            cookies=cookies,
            on_retry=self._on_retry,
        )

    def run(self) -> int:
        args = self.args
        if args.quality < 1:
            raise MediaDLError("--quality must be a positive number")
        if args.retries < 1:
            raise MediaDLError("--retries must be at least 1")
        if args.slot is not None and args.slot < 0:
            raise MediaDLError("--slot is 0-based and cannot be negative")

        url = args.url.strip()
        if not url:
            raise MediaDLError("A URL is required.")

        source = resolve(url, pinterest_api_factory=self._make_api)
        try:
            if source.is_collection(url):
                if args.slot is not None:
                    raise MediaDLError("--slot only applies to pins, not boards.")
                return self._run_collection(source, url)

            pin = source.fetch(
                url,
                FetchOptions(
                    retries=args.retries,
                    cookies_from_browser=args.cookies_from_browser,
                    on_retry=self._on_retry,
                    note=self._note,
                ),
            )
            self._summary(pin.provider, pin.extractor, len(pin.slots), pin.source_url)
            return self._run_pin(source, pin)
        finally:
            source.close()

    def _run_collection(self, source: Source, url: str) -> int:
        slug = slugify(url.rstrip("/").rsplit("/", 1)[-1]) or "board"
        self.console.print(f"[dim]Reading board {slug} through yt-dlp…[/dim]")
        result = download_collection(
            url,
            self.args.out,
            cookies_from_browser=self.args.cookies_from_browser,
            retries=self.args.retries,
            on_retry=self._on_retry,
            fetched_at=self.fetched_at,
        )
        entries = len(result.files) + len(result.failures)
        self._summary(source.name, "PinterestCollection", entries, url)
        if self.args.manifest:
            result.manifest_path = result.collection_dir / "manifest.json"
            payload = result.to_dict()
            payload["source_url"] = result.source_url
            payload["files"] = [
                item.to_dict(base_dir=result.collection_dir) for item in result.files
            ]
            payload["source"] = {
                "provider": source.name,
                "extractor": "PinterestCollection",
                "url": url,
                "entries": entries,
            }
            write_manifest(result.manifest_path, payload)

        if self.args.json:
            print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        else:
            self._print_collection(result)
        return 1 if result.failures else 0

    def _run_pin(self, source: Source, pin: Pin) -> int:
        pin_dir = self.args.out / safe_path_component(pin.pin_id)
        if self.args.slot is not None:
            known = {slot.index for slot in pin.slots}
            if self.args.slot not in known:
                raise MediaDLError(
                    f"Slot {self.args.slot} does not exist; pin has slots "
                    f"{sorted(known) or 'none'}."
                )

        files: list[DownloadedFile] = []
        skipped: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []
        slots = self._selected_slots(pin)
        if not any(slot.kind in {"video", "embed"} for slot in slots):
            if self.args.slot is not None:
                raise NoVideoError(
                    f"Slot {self.args.slot} on {pin.pin_id} is image-only; nothing to download."
                )
            raise NoVideoError(f"{pin.pin_id} contains no downloadable video.")

        # Create the directory only after the no-video check, so an image-only
        # pin does not leave an empty output directory behind.
        pin_dir.mkdir(parents=True, exist_ok=True)

        for slot in slots:
            if slot.kind not in {"video", "embed"}:
                skipped.append(
                    {
                        "slot": slot.index,
                        "reason": "image-only" if slot.kind == "image" else "no video",
                    }
                )
                continue

            filename = build_filename(pin.pin_id, slot.index, slot.slug)
            dest = pin_dir / filename
            try:
                outcome = source.download_slot(
                    pin,
                    slot,
                    dest,
                    DownloadOptions(
                        quality=self.args.quality,
                        cookies_from_browser=self.args.cookies_from_browser,
                        retries=self.args.retries,
                        on_retry=self._on_retry,
                        note=self._note,
                    ),
                )
                written = outcome.path or dest
                downloaded = self._file_record(slot, written, outcome)
                files.append(downloaded)
                self.console.print(
                    f"[green]✓[/green] slot {slot.index:02d} "
                    f"{human_size(downloaded.size_bytes)} → {downloaded.filename}"
                )
            except MediaDLError as exc:
                failures.append({"slot": slot.index, "error": str(exc)})
                self._slot_error(slot, exc)

        result = PinResult(
            pin=pin,
            output_dir=pin_dir,
            files=files,
            skipped=skipped,
            failures=failures,
            manifest_path=None,
            fetched_at=self.fetched_at,
        )
        if self.args.manifest:
            result.manifest_path = pin_dir / "manifest.json"
            payload = result.to_dict()
            payload["source_url"] = pin.source_url
            payload["files"] = [item.to_dict(base_dir=pin_dir) for item in result.files]
            payload["source"] = {
                "provider": pin.provider,
                "extractor": pin.extractor,
                "url": pin.source_url,
                "entries": len(pin.slots),
            }
            payload["tool"] = {"name": "mediadl", "version": __version__}
            write_manifest(result.manifest_path, payload)

        if self.args.json:
            print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        else:
            self._print_pin(pin, result, pin_dir)
        return 1 if failures else 0

    def _selected_slots(self, pin: Pin) -> list[Slot]:
        if self.args.slot is None:
            return pin.slots
        return [pin.slot(self.args.slot)]

    def _file_record(
        self,
        slot: Slot,
        dest: Path,
        outcome: SlotDownload,
    ) -> DownloadedFile:
        stat = dest.stat()
        media = outcome.media
        return DownloadedFile(
            slot=slot.index,
            filename=dest.name,
            path=dest,
            size_bytes=stat.st_size,
            sha256=sha256_file(dest),
            url=media.url if media is not None else outcome.url,
            duration_s=media.duration_s if media is not None else None,
            width=media.width if media is not None else None,
            height=media.height if media is not None else None,
            format_id=media.format_id if media is not None else None,
            method=outcome.method,
        )

    def _slot_error(self, slot: Slot, exc: BaseException) -> None:
        self.error_console.print(f"[red]error:[/red] slot {slot.index}: {exc}")

    def _print_pin(self, pin: Pin, result: PinResult, pin_dir: Path) -> None:
        title = pin.title or pin.kind.value
        self.console.print(f"\n[bold]{pin.pin_id}[/bold] · {title} · [dim]{pin.source_url}[/dim]")
        if pin.uploader.name or pin.uploader.username:
            who = pin.uploader.name or pin.uploader.username
            self.console.print(f"[dim]by {who}[/dim]")
        if result.files:
            table = Table(show_header=True, header_style="bold")
            table.add_column("Slot", justify="right")
            table.add_column("File")
            table.add_column("Duration", justify="right")
            table.add_column("Size", justify="right")
            table.add_column("SHA-256")
            for item in result.files:
                duration = f"{item.duration_s:.2f}s" if item.duration_s is not None else "—"
                table.add_row(
                    "—" if item.slot is None else str(item.slot),
                    item.filename,
                    duration,
                    human_size(item.size_bytes),
                    item.sha256[:12],
                )
            self.console.print(table)
        if result.skipped:
            details = ", ".join(f"{item['slot']}: {item['reason']}" for item in result.skipped)
            self.console.print(f"[dim]Skipped: {details}[/dim]")
        if result.failures:
            self.console.print(f"[red]{len(result.failures)} slot(s) failed[/red]")
        self.console.print(
            f"[green]{len(result.files)} file(s)[/green] · "
            f"{human_size(sum(item.size_bytes for item in result.files))} · "
            f"[dim]{pin_dir}[/dim]"
        )
        if result.manifest_path:
            self.console.print(f"[dim]manifest: {result.manifest_path}[/dim]")

    def _print_collection(self, result: CollectionResult) -> None:
        self.console.print(
            f"\n[bold]{result.title or 'board'}[/bold] · [dim]{result.source_url}[/dim]"
        )
        table = Table(show_header=True, header_style="bold")
        table.add_column("File")
        table.add_column("Size", justify="right")
        table.add_column("SHA-256")
        for item in result.files:
            table.add_row(item.filename, human_size(item.size_bytes), item.sha256[:12])
        if result.files:
            self.console.print(table)
        if result.failures:
            self.console.print(f"[red]{len(result.failures)} item(s) failed[/red]")
        self.console.print(
            f"[green]{len(result.files)} file(s)[/green] · "
            f"{human_size(sum(item.size_bytes for item in result.files))} · "
            f"[dim]{result.collection_dir}[/dim]"
        )
        if result.manifest_path:
            self.console.print(f"[dim]manifest: {result.manifest_path}[/dim]")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    error_console = Console(stderr=True)
    try:
        return App(args).run()
    except MediaDLError as exc:
        error_console.print(f"[bold red]error:[/bold red] {exc}")
        return 2
    except KeyboardInterrupt:
        error_console.print("\n[dim]interrupted[/dim]")
        return 130
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        if args.debug:
            error_console.print_exception()
        else:
            error_console.print(
                f"[bold red]error:[/bold red] unexpected {exc.__class__.__name__}: {exc}"
            )
            error_console.print("[dim]Re-run with --debug for a traceback.[/dim]")
        return 1


if __name__ == "__main__":
    sys.exit(main())
