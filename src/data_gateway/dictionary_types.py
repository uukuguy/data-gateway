"""Administrative field type comparisons for Dameng catalog evidence."""

import re

DAMENG_TYPE_FAMILIES = {
    "D": {"DATE"},
    "T": {"TIMESTAMP"},
    "INT": {"INT", "INTEGER"},
    "N": {"DEC", "DECIMAL", "NUMERIC", "NUMBER"},
    "VC": {"VARCHAR", "VARCHAR2"},
}


def compare_type(declared, column):
    if column is None:
        return "physical_column_unavailable"
    spelling = "".join((declared or "").split()).upper()
    match = re.fullmatch(r"(D|T|INT|N|VC)(?:\((\d+)(?:,(\d+))?\))?", spelling)
    if match is None:
        return "standard_type_unmapped"
    family, size, scale = match.groups()
    if column["DATA_TYPE"].upper() not in DAMENG_TYPE_FAMILIES[family]:
        return "type_family_differs"
    if size is None:
        return "declared_type_matched" if family in {"D", "T", "INT"} else "standard_parameters_missing"
    if family == "VC" and scale is None:
        # DATA_LENGTH can be byte-based, so report a catalog length difference only.
        observed = column.get("DATA_LENGTH")
        if observed is None:
            return "physical_parameters_missing"
        return "catalog_length_matched" if int(observed) == int(size) else "catalog_length_differs"
    if family != "N" or scale is None:
        return "standard_parameters_missing"
    observed = column.get("DATA_PRECISION"), column.get("DATA_SCALE")
    if None in observed:
        return "physical_parameters_missing"
    return ("declared_type_matched" if tuple(map(int, observed)) == (int(size), int(scale))
            else "type_parameters_differ")
