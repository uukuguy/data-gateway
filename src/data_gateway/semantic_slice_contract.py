"""Registered input modes and projections for reusable substation jurisdiction views."""

SCHEMA = "gateway-slice-view/2"
INPUT_MODES = [
    {"mode": "by_id", "required": ["substation_id"],
     "filters": [{"param": "substation_id", "column": "ID", "op": "exact"}]},
    {"mode": "by_name", "required": ["substation_name"],
     "filters": [{"param": "substation_name", "column": "NAME",
                  "op": "exact_then_normalized_contains", "max_candidates": 10}]},
]
PROFILE = {
    "domain": "grid_topology", "entity_types": ["substation", "grid", "region"],
    "applicable_questions": ["查询变电站行政省份和调度省网归属"],
    "synonyms": ["站点", "厂站", "行政区划", "调度管辖", "substation", "province"],
    "grain": "one_row_per_matched_substation",
    "output_semantics": {"admin_province": "行政区划省级名称", "dispatch_provincial_grid": "调度管辖省级电网"},
}
# Discovery wording is independent of the immutable saved query identity.
JURISDICTION_CAPABILITIES = {"substation": ["行政省份与调度省网归属"]}
JURISDICTION_ALIASES = ["变电站归属", "归哪个省网", "属于哪个省", "省网归属", "substation jurisdiction"]
PROJECTIONS = [
    {"kind": "dictionary_decode", "source_column": "REGION",
     "registered_relation": "SG_CON_SUBSTATION_B.REGION->SG_DIC_REGION.CODE",
     "outputs": ["admin_province", "region_chain"]},
    {"kind": "hierarchy_chain", "source_column": "PG_ID", "max_hops": 6,
     "registered_relation": "SG_CON_SUBSTATION_B.PG_ID->SG_CON_PWRGRID_B.ID(PARENT_ID)",
     "outputs": ["dispatch_provincial_grid", "grid_chain"]},
]


def call_schema(ref):
    return {"type": "object", "required": ["slice_view_id", "parameters"], "additionalProperties": False,
            "properties": {"slice_view_id": {"const": ref}, "parameters": {
                "oneOf": [{"type": "object", "required": mode["required"], "additionalProperties": False,
                           "properties": {key: {"type": "string", "minLength": 1, "maxLength": 256}
                                          for key in mode["required"]}} for mode in INPUT_MODES]}}}
