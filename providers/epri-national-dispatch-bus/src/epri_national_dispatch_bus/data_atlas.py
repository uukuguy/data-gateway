"""Local navigation over active catalog generations."""

import json
import re

SCOPE_TAGS = {
    "含低压分布式口径": "distributed_low_voltage",
    "全社会口径": "society_scope",
    "并网口径": "grid_connected",
    "全口径优先": "full_scope",
    "调度口径": "dispatch_scope",
    "直调口径": "direct_dispatch",
}

DOMAINS = {
    "load": ("负荷", "用电", "发受"),
    "generation": ("发电", "出力"),
    "wind": ("风电", "风力", "风机"),
    "solar": ("光伏", "太阳能"),
    "distributed": ("分布式",),
    "renewable": ("新能源", "可再生"),
    "thermal": ("火电", "煤电"),
    "hydro": ("水电",),
    "nuclear": ("核电",),
    "storage": ("储能",),
    "pumped_storage": ("抽水蓄能", "抽蓄"),
    "tie_line": ("联络线", "联络"),
    "section": ("断面",),
    "reserve": ("备用",),
    "curtailment": ("弃风", "弃光", "弃电"),
    "market": ("市场","现货","出清","成交"),
    "balance": ("平衡",),
}


# Additional classification is descriptive. A broad class alone must never
# promote a different electrical quantity or a different market product.
EXTRA_DOMAINS = {
    "hydrology": ("水位", "水头", "水量", "流量", "水流", "库容", "水域", "蒸发损失", "水库", "蓄能值", "来水", "蓄能率"),
    "weather": ("风速", "风向", "气温", "气压", "降雨", "雨量", "降水", "辐照", "湿度", "日照"),
    "electrical": ("有功", "无功", "功率", "电流", "电压", "频率", "功角", "电力", "电量"),
    "transmission": ("输电", "送受电", "直流侧", "交流侧", "输送", "外送", "受端", "送端", "通道阻塞", "受电", "通道裕度", "通道利用率"),
    "regulation": ("调节能力", "调节速率", "爬坡", "调峰", "调频", "可调", "日内调节"),
    "market": ("电价", "交易", "结算", "报价", "网损价格"),
    "physical_measurement": ("温度", "压力"),
    "operational_limits": ("限额", "受阻", "上限", "下限", "约束"),
    "supply": ("供电能力", "顶峰能力", "限电"),
    "system_security": ("等效惯量", "稳控", "故障", "通讯中断"),
    "reporting": ("监测装置", "密通率", "报表", "报送", "是否", "是/否", "专业队伍", "工作例会"),
    "pumping": ("机组抽水",),
    "emissions": ("碳排放", "二氧化碳", "污染物"),
    "equipment": ("容量", "抽头位置", "设备能力", "负载率", "状态", "空载过流", "停备", "装机", "检修", "开机", "停机", "停运", "台数", "健康状态", "档位", "荷电状态"),
}

QUANTITIES = (
    "厂用电率", "通道利用率", "短路比", "在线率", "密通率", "发电能力", "设备能力",
    "库存量", "调节需求", "调频需求", "备用裕度", "通道裕度", "裕度", "抽头位置",
    "蒸发损失", "可切量", "通道阻塞", "来水", "目标值", "空载过流", "正备用", "负备用",
    "是/否", "评价结果", "荷电状态", "健康状态", "状态", "档位", "蓄能率", "损失量",
    "调节量", "调节裕度", "供电能力", "顶峰能力", "线路数", "数量", "阻塞情况", "备用需求",
    "电价", "价格", "比率", "负荷率", "负载率", "占比", "变化速率", "调节速率", "变化量",
    "最大值时刻", "最小值时刻", "时刻", "持续时间", "传播时间", "台数", "碳排放量",
    "电量", "频率", "容量", "有功", "无功", "电压", "电流", "功率", "电力",
    "温度", "气温", "湿度", "风速", "风向", "气压", "降水", "雨量", "辐照度",
    "水位", "水头", "流量", "水量", "库容", "压力", "压降", "蓄能值",
    "调节能力", "可调能力", "输送能力", "出力", "限额", "负荷", "基准值",
)


def extract_metric_facets(row, codes):
    from .measurements import OBJ_ID_EXPECTED_TABLE, ROUTES

    code = str(codes.get("OBJ_ID") or row.get("OBJ_ID") or "")
    table = (
        OBJ_ID_EXPECTED_TABLE.get(code)
        if code
        else codes.get("TABLE_NAME_ENG") or row.get("TABLE_NAME_ENG")
    )
    method = next((m for m, (_, t) in ROUTES.items() if t == table), None)
    text = " ".join(str(row.get(k) or "") for k in ("NAME_CHN", "DESCR"))
    scope = next(
        (
            tag
            for tag, words in [
                ("distributed_low_voltage", ("低压分布式",)),
                ("society_scope", ("全社会",)),
                ("full_scope", ("全口径",)),
                ("direct_dispatch", ("直调",)),
                ("dispatch_scope", ("调度",)),
                ("grid_connected", ("并网", "接入电网")),
            ]
            if any(w in text for w in words)
        ),
        "unspecified",
    )
    # A transaction constrained by a limit is not itself a transfer limit.
    constrained_trade = "限额买入电量" in text or "限额卖出电量" in text
    temporal = "constrained_trade" if constrained_trade else next(
        (
            tag
            for tag, words in [
                ("forecast_ultra_short", ("超短期预测",)),
                ("forecast_day_ahead", ("日前预测", "日前预报")),
                ("forecast_short", ("短期预测", "预测", "预报")),
                ("plan", ("计划",)),
                (
                    "limit",
                    (
                        "限额",
                        "上限",
                        "下限",
                        "限值",
                        "受阻",
                        "可切负荷",
                        "理论功率",
                        "可用功率",
                    ),
                ),
            ]
            if any(w in text for w in words)
        ),
        "actual",
    )
    domains = [k for k, words in DOMAINS.items() if any(w in text for w in words)]
    domains.extend(k for k, words in EXTRA_DOMAINS.items()
                   if k not in domains and any(w in text for w in words))
    quantity = next((q for field in ("NAME_CHN", "DESCR") for q in QUANTITIES
                     if q in str(row.get(field) or "")), None)
    if "::数(Num)" in text:
        quantity = "数量"
    return {
        "object_code": code,
        "measurement_method": method,
        "scope_tag": scope,
        "domain_tags": domains,
        "quantity_tag": quantity,
        "direction_tag": next((v for w, v in (("正向", "forward"), ("反向", "reverse"))
                               if w in text and not ("正向" in text and "反向" in text)), None),
        "horizon_tags": [w for w in ("日内", "日前", "周前", "月前", "年前", "中长期") if w in text],
        "temporal_tag": temporal,
    }


def table_family(name):
    # Preserve the original structural marker without inferring sample cadence.
    marker = re.search(r"_(H[0-9]+S?|HD|B|M)_", name)
    if marker and "_H1_MEA_" not in name:
        return marker.group()
    return next(
        (p for p in ("_H1_MEA_", "_H_WEATHERLIVE_", "_H_PATH_", "_F_", "_H_", "_R_", "_S_", "_P_", "_C_") if p in name),
        next((p for p in ("_B","_C","_P","_R","_S","_F") if name.endswith(p)), "other"),
    )


def _fresh(catalog, db, target):
    state = db.execute("SELECT active,updated FROM targets WHERE key=?", (target,)).fetchone()
    return bool(state and state[0] and state[1] is not None
                and 0 <= catalog.clock() - state[1] < catalog.interval(target))


def _records(catalog, target):
    if hasattr(catalog, "atlas_records"):
        return catalog.atlas_records(target)
    if target in ("dictionary:metrics", "dictionary:tables"):
        catalog.atlas()
        table = (
            "atlas_metrics" if target.endswith("metrics") else "atlas_table_families"
        )
        with catalog.db() as db:
            db.execute("BEGIN")
            if not _fresh(catalog, db, target):
                return []
            rows = db.execute(
                "SELECT a.payload FROM "
                + table
                + " a JOIN targets t ON t.active=a.generation WHERE t.key=?",
                (target,),
            ).fetchall()
        return [json.loads(r[0]) for r in rows]
    with catalog.db() as db:
        rows = db.execute(
            "SELECT r.payload FROM records r JOIN targets t ON r.target=t.key AND r.generation=t.active WHERE r.target=?",
            (target,),
        ).fetchall()
    return [json.loads(r[0]) for r in rows]


def resolve_object_locally(catalog, table, object_name):
    if not getattr(catalog, "has_object_directory", True):
        return {"candidates": [], "choice_points": []}
    name = str(object_name).strip()
    aliases = {name}
    if table == "SG_CON_PWRGRID_B":
        stem = re.sub(r"(省电网|省网|电网|省)$", "", name)
        if stem:
            aliases.update(
                stem + suffix for suffix in ("", "省", "电网", "省网", "省电网")
            )
    with catalog.db() as db:
        db.execute("BEGIN")
        if not _fresh(catalog, db, "model:" + table):
            return {"candidates": [], "choice_points": []}
        rows = db.execute(
            """SELECT r.payload FROM records r JOIN targets t
               ON t.key=r.target AND t.active=r.generation
               WHERE r.target=? AND trim(json_extract(r.payload,'$.attributes.NAME'))
               IN (SELECT value FROM json_each(?)) ORDER BY r.identity""",
            ("model:" + table, json.dumps(sorted(aliases))),
        )
        candidates = [json.loads(row[0]) for row in rows]
    return {
        "candidates": candidates,
        "choice_points": [
            {
                "kind": "object_identity",
                "candidates": candidates,
                "recommended_option_id": None,
                "ranking_basis": "user_confirmation_recommended",
            }
        ]
        if len(candidates) > 1
        else [],
    }


def summarize_table_families(catalog, query="", object_code=None):
    groups = {}
    for item in _records(catalog, "dictionary:tables"):
        row = item["attributes"]
        name = str(
            item.get("source_codes", {}).get("TABLE_NAME_ENG")
            or row.get("TABLE_NAME_ENG")
            or ""
        )
        if (
            object_code
            and str(
                item.get("source_codes", {}).get("OBJECT_CODE")
                or row.get("OBJECT_CODE")
                or ""
            )
            != object_code
        ):
            continue
        if (
            query
            and query.casefold()
            not in (name + " " + str(row.get("TABLE_NAME_CHN") or "")).casefold()
        ):
            continue
        family = item.get("facets", {}).get("family") or table_family(name)
        groups.setdefault(family, []).append({**row, "TABLE_NAME_ENG": name})
    return [
        {"family": k, "count": len(v), "tables": v[:3]}
        for k, v in sorted(groups.items())
    ]


def composite_kind(query):
    return (
        "renewable_share"
        if "渗透率" in query
        else "net_load"
        if "净负荷" in query
        else "renewable"
        if "新能源" in query
        else None
    )


def component_catalog(catalog, table):
    """Use one complete generation or a bounded, object-scoped live read."""
    records = _records(catalog, "dictionary:metrics")
    if records or hasattr(catalog, "atlas_records"):
        return records, "local_atlas", True

    from .directory_catalog import normalized

    expected = None
    seen = set()
    for index in range(1, 9):
        page = catalog.directory("metrics", table=table, page_index=index, limit=200, refresh=True)
        if expected is None:
            expected = page["reported_count"]
        if expected != page["reported_count"] or expected > 1600:
            break
        for row, codes in zip(page["rows"], page["codes"], strict=True):
            key = tuple(codes.get(k) or row.get(k) for k in ("OBJ_ID", "MEAS_ID"))
            if key in seen:
                return [], "source", False
            seen.add(key)
            records.append(normalized("metrics", row, codes))
        if page["next_page"] is None:
            if len(records) == expected:
                return records, "source", True
            break
        if not page["rows"] or page["next_page"] != index + 1:
            break
    return [], "source", False


def search_atlas_metrics(
    catalog,
    query,
    *,
    method=None,
    business_scope=None,
    object_id=None,
    binding_atlas=None,
    limit=8,
    records=None,
):
    matched = []
    query_tags = [k for k, v in DOMAINS.items() if any(w in query for w in v)]
    composite = composite_kind(query)
    if composite:
        query_tags = list(
            dict.fromkeys(
                query_tags
                + (
                    ["load", "wind", "solar"]
                    if composite in ("renewable_share", "net_load")
                    else ["wind", "solar"]
                )
            )
        )
    counts = (
        binding_atlas.verified_metric_counts(catalog.bus.fingerprint, method, object_id)
        if binding_atlas and object_id and method
        else {}
    )
    if records is None:
        records = _records(catalog, "dictionary:metrics")
    for item in records:
        row = item["attributes"]
        facets = item.get("facets") or extract_metric_facets(
            row, item.get("source_codes", {})
        )
        if method and facets["measurement_method"] != method:
            continue
        text = str(row.get("NAME_CHN") or "") + " " + str(row.get("DESCR") or "")
        hits = sum(tag in facets["domain_tags"] for tag in query_tags)
        metric_id = str(
            item.get("source_codes", {}).get("MEAS_ID") or row.get("MEAS_ID") or ""
        )
        explicit = query == metric_id or query == row.get("NAME_CHN")
        if not metric_id:
            continue
        if not explicit:
            if query in {
                "负荷",
                "负荷曲线",
                "电网负荷",
                "运行负荷",
                "用电负荷",
                "省网负荷",
                "电网运行负荷",
            }:
                if any(
                    term in text
                    for term in (
                        "负荷控制",
                        "占负荷",
                        "可切负荷",
                        "预计",
                        "最小时刻",
                        "行业负荷",
                    )
                ):
                    continue
            if any(word in query for word in ("预测", "预报")) and not facets[
                "temporal_tag"
            ].startswith("forecast"):
                continue
            if "计划" in query and facets["temporal_tag"] != "plan":
                continue
            if "限额" in query and "限额" not in text:
                continue
            if facets["temporal_tag"] == "constrained_trade" and not any(
                word in query for word in ("买入", "卖出", "电量")
            ):
                continue
            if query and query not in text and not hits:
                continue
            if any(
                term in text for term in ("作废", "废弃", "负荷管理", "需求响应")
            ) and not any(
                term in query for term in ("作废", "废弃", "负荷管理", "需求响应")
            ):
                continue
            if facets["temporal_tag"] != "actual" and not any(
                word in query
                for word in (
                    "预测",
                    "预报",
                    "计划",
                    "限额",
                    "上限",
                    "下限",
                    "限值",
                    "受阻",
                    "理论",
                    "可用",
                    "可切",
                )
            ):
                continue
        score = 1000 if explicit else hits * 10 + (15 if query and query in text else 0)
        if "负荷" in query and "发受" in text and ("有功" in text or "电力" in text):
            score += 20
        if business_scope and facets["scope_tag"] == SCOPE_TAGS.get(business_scope):
            score += 12
        if "有功" in text or "电力" in text:
            score += 6
        if (
            any(
                term in text
                for term in (
                    "无功",
                    "电量",
                    "容量",
                    "占比",
                    "比率",
                    "占负荷",
                    "作废",
                    "废弃",
                    "负荷管理",
                    "需求响应",
                )
            )
            and not explicit
        ):
            score -= 30
        candidate = {**row, **facets, "MEAS_ID": metric_id, "score": score, "semantic_score": score}
        if counts.get(metric_id):
            candidate["verified_binding_count"] = counts[metric_id]
            candidate["score"] += 8
        if composite:
            candidate["composite_query"] = composite
            candidate["suggested_components"] = (
                ["load", "wind", "solar"]
                if composite in ("renewable_share", "net_load")
                else ["wind", "solar"]
            )
            candidate["suggested_tool"] = "analyze_national_measurement_series"
        matched.append(candidate)
    return sorted(matched, key=lambda r: (-r["score"], str(r.get("MEAS_ID", ""))))[
        :limit
    ]


def object_tables(catalog):
    """Use a unique base table from this fresh catalog, without granting a measurement route."""
    from .measurements import OBJ_ID_EXPECTED_TABLE

    if hasattr(catalog, 'atlas_records'):
        version = catalog.revision
    elif hasattr(catalog, 'db'):
        with catalog.db() as db:
            if not _fresh(catalog, db, 'dictionary:tables'):
                return OBJ_ID_EXPECTED_TABLE
            version = db.execute("SELECT active FROM targets WHERE key='dictionary:tables'").fetchone()[0]
    else:
        return OBJ_ID_EXPECTED_TABLE
    cached = getattr(catalog, '_atlas_owners', None)
    if cached and cached[0] == version:
        return cached[1]
    by_code, by_name = {}, {}
    for item in _records(catalog, 'dictionary:tables'):
        attrs, codes = item['attributes'], item.get('source_codes', {})
        code = str(codes.get('OBJECT_CODE') or attrs.get('OBJECT_CODE') or '')
        name = str(codes.get('TABLE_NAME_ENG') or attrs.get('TABLE_NAME_ENG') or '')
        if code and name.endswith('_B'):
            by_code.setdefault(code, set()).add(name)
            by_name.setdefault(name, set()).add(code)
    owners = dict(OBJ_ID_EXPECTED_TABLE)
    for code, names in by_code.items():
        if len(names) == 1:
            name = next(iter(names))
            if len(by_name[name]) == 1 and name not in OBJ_ID_EXPECTED_TABLE.values():
                owners.setdefault(code, name)
    catalog._atlas_owners = version, owners
    return owners
