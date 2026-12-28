"""Module entry point for ``python -m dsuite``."""

from __future__ import annotations

import sys


def _run() -> int:
    from dsuite.cli import main

    return int(main() or 0)


if __name__ == "__main__":
    raise SystemExit(_run())
