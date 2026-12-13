"""Recognize complete numeric and temporal type declarations, never identifier fragments."""

from datetime import datetime, time
import re

_NUMERIC = re.compile(
    r"(?:TINYINT|SMALLINT|MEDIUMINT|INT(?:EGER|2|4|8)?|BIGINT|BIG INT|"
    r"UNSIGNED BIG INT|NUMBER|NUMERIC|DECIMAL|REAL|FLOAT|DOUBLE(?: PRECISION)?)"
    r"(?:\s*\(\s*\d+\s*(?:,\s*-?\d+\s*)?\))?"
)


def numeric_type(declared):
    return (
        isinstance(declared, str)
        and _NUMERIC.fullmatch(" ".join(declared.upper().split())) is not None
    )


_TEMPORAL = re.compile(r"(TIME|DATETIME|TIMESTAMP)(?:\s*\(\s*[0-9]\s*\))?")


def temporal_kind(declared):
    """A time of day cannot locate a record on a calendar."""
    if not isinstance(declared, str):
        return None
    name = declared.strip().upper()
    if name == "DATE":
        return "calendar"
    match = _TEMPORAL.fullmatch(name)
    if match:
        return "clock" if match[1] == "TIME" else "calendar"
    return None


def valid_temporal_bound(kind, value):
    """Check ISO shape and date validity without reformatting the bound for SQL."""
    if not isinstance(value, str):
        return False
    try:
        if kind == "clock":
            if not re.match(r"^[0-9]{2}:[0-9]{2}", value):
                return False
            time.fromisoformat(value)
        else:
            datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def decimal_text_columns(driver_name, columns):
    """Only SQLite snapshots can expose a decimal declaration over text storage."""
    if driver_name != 'sqlite':
        return set()
    return {
        c['name'] for c in columns
        if numeric_type(c['data_type'])
        and c['data_type'].split('(')[0].strip().upper() in {'NUMBER', 'DECIMAL', 'NUMERIC'}
        and re.search(r'CHAR|CLOB|TEXT', c.get('storage_data_type') or '', re.I)
    }
