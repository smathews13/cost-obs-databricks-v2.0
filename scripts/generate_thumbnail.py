#!/usr/bin/env python3
"""Render the canonical v2 SVG thumbnail and keep deploy copies in sync."""

from __future__ import annotations

import argparse
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "docs" / "cost-obs-thumbnail-v2.svg"
OUTPUTS = (
    ROOT / "thumbnail.png",
    ROOT / "app" / "frontend" / "public" / "thumbnail.png",
    ROOT / "app" / "static" / "thumbnail.png",
)


def render() -> bytes:
    with pymupdf.open(stream=SOURCE.read_bytes(), filetype="svg") as document:
        pixmap = document[0].get_pixmap(matrix=pymupdf.Matrix(1, 1), alpha=False)
        return pixmap.tobytes("png")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    payload = render()
    stale = [path for path in OUTPUTS if not path.is_file() or path.read_bytes() != payload]
    if args.check:
        if stale:
            raise SystemExit(
                f"{', '.join(str(path.relative_to(ROOT)) for path in stale)} is stale; "
                f"run {Path(__file__).name}"
            )
        return 0
    for path in OUTPUTS:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
