"""Command-line entry point. One subcommand per engine stage (see PLAN.md).

Each stage is a module `segue.stages.<name>` with:

    def add_arguments(parser): ...   # optional; extra flags for this stage
    def run(args) -> int: ...        # args.playlist is the playlist argument

Stage modules must import heavy libraries (librosa, torch, googleapiclient)
inside run(), not at module top, so `segue --help` stays fast.
"""

from __future__ import annotations

import argparse
import importlib
import sys

STAGES: dict[str, str] = {
    "ingest": "read a playlist and download its audio into cache/",
    "measure": "measure key, tempo, loudness, brightness and fingerprint per track",
    "describe": "summarise a playlist's measurements for choosing a sound profile",
    "tag": "describe each track by tags, from its measurements and sound",
    "suggest": "find, measure and rank candidate tracks",
    "chapters": "group tracks into mood chapters",
    "order": "order tracks inside chapters by seam cost and park long tracks",
    "report": "write the proposal as a report for review",
    "progression": "draw the proposal as one page of charts",
    "apply": "write an approved proposal to YouTube",
    "restore": "put a playlist back to a saved snapshot",
}


def _load(name: str):
    module_name = f"segue.stages.{name}"
    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        if error.name == module_name:
            return None
        raise


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="segue", description="Playlists ordered by measured sound.")
    sub = parser.add_subparsers(dest="stage", required=True)
    for name, help_text in STAGES.items():
        stage = sub.add_parser(name, help=help_text)
        stage.add_argument("playlist", help="playlist URL, a name from segue.local.toml, or a local playlist id")
        module = _load(name)
        if module is not None and hasattr(module, "add_arguments"):
            module.add_arguments(stage)
    return parser


def main(argv: list[str] | None = None) -> int:
    # A redirected Windows console cannot encode every title; replace, do not crash.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(errors="replace")
            except (OSError, ValueError):
                pass
    args = build_parser().parse_args(argv)
    module = _load(args.stage)
    if module is None:
        print(f"segue {args.stage}: not built yet (see PLAN.md)", file=sys.stderr)
        return 2
    return module.run(args) or 0


if __name__ == "__main__":
    sys.exit(main())
