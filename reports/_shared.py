"""
Shared helpers for reports/snapshot.py and reports/digest.py.
"""
import re
from datetime import date as _date

# Path-safe shape: exactly YYYY-MM-DD, no separators/traversal characters
# allowed anywhere in the string.
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def validate_date(date_str: str) -> None:
    """Raise ValueError unless date_str is both shaped exactly like
    YYYY-MM-DD (rejecting path traversal attempts such as '../../etc/passwd'
    or extra path segments) AND a real calendar date (rejecting
    shape-valid-but-nonsense dates like '2026-99-99' or '2026-02-31',
    which a regex-only check would incorrectly accept)."""
    if not _DATE_RE.match(date_str):
        raise ValueError(f"Invalid date format: {date_str!r}")
    try:
        _date.fromisoformat(date_str)
    except ValueError:
        raise ValueError(f"Invalid date format: {date_str!r}")
