"""CSV that a spreadsheet can open without running anything (names come from the homelab)."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from typing import Any


def csv_cell(value: str) -> str:
    """A cell that a spreadsheet must not run as a formula.

    Leading whitespace/control characters count too: some importers trim
    them before deciding a cell is a formula ("\t=SUM(...)" must not slip by).
    """
    return "'" + value if value.lstrip(" \t\r\n")[:1] in ("=", "+", "-", "@") else value


def csv_text(rows: Iterable[Iterable[Any]]) -> str:
    out = io.StringIO()
    csv.writer(out).writerows([csv_cell(str(value)) for value in row] for row in rows)
    return out.getvalue()
