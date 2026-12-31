"""Command-line entry point. One subcommand per engine stage (see PLAN.md)."""

from __future__ import annotations

import argparse
import sys

# stage name -> (help text, PLAN.md phase that builds it)
STAGES: dict[str, tuple[str, int]] = {
    "ingest": ("read a playlist and download its audio into cache/", 1),
    "measure": ("measure key, tempo, loudness, brightness and fingerprint per track", 2),
    "chapters": ("group tracks into mood chapters", 3),
    "order": ("order tracks inside chapters by seam cost and park long tracks", 3),
    "report": ("write the proposal as a report for review", 3),
    "apply": ("write an approved order to the playlist, after a snapshot", 5),
    "restore": ("put a playlist back to a saved snapshot", 5),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="segue", description=__doc__)
    sub = parser.add_subparsers(dest="stage", required=True)
    for name, (help_text, _phase) in STAGES.items():
        stage = sub.add_parser(name, help=help_text)
        stage.add_argument("playlist", help="playlist URL, or a name from segue.local.toml")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    phase = STAGES[args.stage][1]
    print(f"segue {args.stage}: not built yet (PLAN.md phase {phase})", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
