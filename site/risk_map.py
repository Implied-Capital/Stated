"""Generate a separate map from a local comparison, leaving the historical site files untouched."""

from argparse import ArgumentParser
import json
from pathlib import Path

from stated.risk.map import generate


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="completed local risk comparison directory")
    parser.add_argument("display", type=Path, help="company labels, dates, capitalization and disclosure excerpts")
    parser.add_argument("output", type=Path, help="new directory outside the website")
    parser.add_argument("--keep", type=int, default=8, help="strongest links per company")
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parent):
        parser.error("choose an output directory outside the site")
    metadata = json.loads(args.display.read_bytes())
    generate(args.report, metadata, args.output, keep=args.keep)
    print(f"Wrote {len(metadata['dates'])} snapshots and 16 sales shards to {args.output}")


if __name__ == "__main__":
    main()
