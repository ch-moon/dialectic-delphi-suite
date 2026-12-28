"""Dialectic & Delphi Decision Science Suite (v2.1.0) — pure Python 3.10+ stdlib."""

from __future__ import annotations

from pathlib import Path

__version__ = "2.1.0"

PACKAGE_ROOT: Path = Path(__file__).resolve().parent
PLUGIN_ROOT: Path = PACKAGE_ROOT.parent.parent

from dsuite.core.isolation import HarnessError, RecursionGuardError  # noqa: E402
from dsuite.core.profiles import ZDRViolationError  # noqa: E402
from dsuite.core.sanitizer import SecretLeakError  # noqa: E402
from dsuite.core.schemas import get_schemas_dir  # noqa: E402

SCHEMAS_DIR: Path = get_schemas_dir()

__all__ = [
    "__version__",
    "PACKAGE_ROOT",
    "PLUGIN_ROOT",
    "SCHEMAS_DIR",
    "get_schemas_dir",
    "HarnessError",
    "RecursionGuardError",
    "SecretLeakError",
    "ZDRViolationError",
]
