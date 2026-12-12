"""Recognize complete numeric type declarations, never identifier fragments."""

import re

_NUMERIC = re.compile(
    r"(?:TINYINT|SMALLINT|MEDIUMINT|INT(?:EGER|2|4|8)?|BIGINT|BIG INT|"
    r"UNSIGNED BIG INT|NUMBER|NUMERIC|DECIMAL|REAL|FLOAT|DOUBLE(?: PRECISION)?)"
    r"(?:\s*\(\s*\d+\s*(?:,\s*-?\d+\s*)?\))?"
)


def numeric_type(declared):
    return isinstance(declared, str) and _NUMERIC.fullmatch(
        " ".join(declared.upper().split())
    ) is not None
