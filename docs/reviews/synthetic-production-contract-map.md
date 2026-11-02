# Synthetic / production contract map

Source-only audit: implementation, checked-in configuration and tests; no real database, runtime export, report or network read. Names below are established by existing adapters, not inferred production schema. SQLite must expose the configured schema consistently (`SG_DATACENTER` in shipping config); changing only a fixture mapping to `main` does not automatically redirect business services whose default schema is `SG_DATACENTER`.

## Native business series

Evidence: `config/gateway.database.sqlite.json`, `database/series.py`, `object_metrics.py`, `business.py`. Every identity table needs `ID, NAME`; relationship fields below allow normal object navigation. Hourly source rows require object key, `MEAS_TYPE, DATASOURCE_ID, CREATE_TIME, V00..V59`; shipping minute mappings use 60-second samples / 3600-second buckets. Do not put four quarter-hour columns into these minute mappings. Supply real synthetic minute slots, or disclose an alternate mapping as a fixture-specific sampling contract.

| Domain / mapping | Identity and relationships | History / object key | Metadata object code |
|---|---|---|---|
| Grid / `grid.minute` | `SG_CON_PWRGRID_B`: `ID, NAME, PARENT_ID` | `SG_CON_PWRGRID_H1_MEA_{year}` / `ID` | `0101` |
| Plant / `plant.minute` | `SG_CON_PLANT_B`: `ID, NAME, CONNECTIVE_PG_ID`; `PLANT_TYPE` for classification | `SG_CON_PLANT_H1_MEA_{year}` / `ID` | `0111` |
| Winding / `winding.minute` | `SG_DEV_TRANSFMWD_B`: `ID, NAME, TRANSFM_ID, ST_ID` | `SG_DEV_TRANSFMWD_H1_MEA_{year}` / `ID` | `1312` |
| Storage / `storage_unit.minute` | `SG_CON_ESUNIT_B`: `ID, NAME, ST_ID` | `SG_CON_ESUNIT_H1_MEA_{year}` / `ID` | `0160`, exact `NAME_ENG=ESUNIT` |
| Line endpoint / `line_end.minute` | `SG_DEV_ACLINEEND_B`: `ID, NAME, LINE_ID, ST_ID` | `SG_DEV_ACLINE_H1_MEA_{year}` / **`ACLINEEND_ID`** | `1210`, exact `NAME_ENG=ACLINEEND` |

`grid.frequency.seconds` uses `SG_CON_PWRGRID_H1S_MEA_{year}`, `ID`, the same 60 value columns, 1-second samples and 60-second buckets. Shared native tools are `list_object_metrics`, `discover_metric_sources`, `get_metric_availability`, `query_object_series`, `query_database_series` and shared statistics/coverage tools. Raw values do not establish SOC scaling, summability or engineering semantics.

Required semantic metadata:

- `SG_SYS_MEAS_B`: `OBJ_ID, MEAS_ID, MEAS_TYPE, TABLE_NAME_ENG, NAME_CHN, DESCR`. Measurement keys must match history `MEAS_TYPE`; `MEAS_TYPE` in the metadata row identifies the unit/type dictionary. Normal object discovery filters `TABLE_NAME_ENG`; storage and line endpoint explicitly bind `OBJ_ID`.
- `SG_DIC_MEASTYPE`: `CODE, DIMENSION`, plus `EFFECT_FLAG='Y'` for strict semantic resolution.
- `SG_META_OBJECT`: `CODE, NAME_ENG, EFFECT_FLAG='Y'` for strict object binding.
- `SG_META_PROPERTY_DIC`: `TABLE_NAME, PROPERTY_NAME, DIC_TABLE_NAME, DIC_CODE, DIC_NAME`; binding must name an `SG_DIC_*` table and `CODE` / `NAME`. Target dictionary needs `CODE, NAME, EFFECT_FLAG='Y'`.
- Metadata and data source identity must agree for `ObjectMetrics` to offer query options. A synthetic dataset manually marked `semantics_confirmed=True` is not a substitute for this discovery path.

## Weather, resource inventory and transfers

| Native capability | Existing exact contract | Limits |
|---|---|---|
| `query_grid_weather` | `SG_CON_PWRGRID_H_WEATHERLIVE_{year}`: `ID, DATASOURCE_ID, DATE_TIME`; metrics `TEMPERATURE, HUMIDITY, PRESSURE, RAIN, WIND_DIRECTION, WIND_VELOCITY` | Grid ID, not weather station ID. Missing metric fields remain explicit. <=31-day bounded reads; no inferred aggregation or coverage. |
| `find_weather_stations` | `SG_COM_WEATHERSTATION_B`: `ID, NAME, NEAR_STATION, LATITUDE, LONGITUDE`; `SG_CON_COMMONSUBSTATION_B`: `ID, NAME, CONNECTIVE_PG_ID`; grid `ID, NAME`; each identity must have primary key `ID` | Declared station-to-grid relation only. `align_grid_weather_with_metric` uses exact timestamps, explicit source IDs, <=24 hours. |
| Resource inventory | Base `SG_CON_PLANT_B`; subtype table `ID` joins plant `ID`. Supported suffixes under `SG_CON_PLANT_B_`: `EESS, PV, WIND, HEAT, HYDRO, NUCLEAR, COAL, GAS, PUMPEDSTORAGE, PVT, NEWENERGY` | Subtypes overlap; do not sum across types. `discover_power_resource_types`, `list_power_resources`, `get_power_resource` are existing tools. |
| Resource attributes | EESS: `RATED_POWER` MW, `RATED_ENERGY` MWh; PV: `CAPACITY` unit unconfirmed, `ENERGY_STORAGE_CAPACITY` MW; WIND: `WINDTURBINE_NUM`; HEAT/NUCLEAR: `CHECKED_P_MAX` MW; HYDRO: `BASE_P` MW, `MWH_PER_YEAR` MWh | Declared inventory, not dispatch availability, forecast or SOC. |
| Transfer route discovery | `SG_CON_CPSMCORRIDOR_B`: **`CORRIDROR_ID, CORRIDROR_NAME`**; `SG_CON_CPSMTLINE_B`: `TLINE_ID, TLINE_NAME`; optional `START_NODE_ID, END_NODE_ID` | Preserve source spelling. Market routes are not physical line paths. |
| Transfer plans | `SG_CON_CPSMCORRIDOR_F_CORRIDORDAM_{year}` / `...CORRIDORIDM...`; `SG_CON_CPSMTLINE_F_TRANSTIELINEDAM_{year}` / `...TRANSTIELINEIDM...`; route key, `PDATE, DATASOURCE_ID, DATA_TYPE, V0015..V2400`; optional `CASE_ID, UPDATE_TIME, TLINE_DIRECTION` | `find_transfer_routes`, `query_transfer_plans`. `UPDATE_TIME` is not verified issue time; slots retain source labels, not inferred interval starts. |
| Transfer semantic bindings | Object `0430/CPSMCORRIDOR` or `0429/CPSMTLINE`; `DATA_TYPE` binds `SG_SYS_MEAS_B.MEAS_ID`; direction resolves via property dictionary | No implicit latest version, unit or direction. |
| Market path membership | `SG_CON_CPSMPATH_B`: `PATH_ID, CORRIDROR_ID`, optional `PATH_NAME`; `SG_CON_CPSMPATH_B_GROUP`: `PATH_ID, TLINE_ID`, optional `TLINE_NO, TLINE_DIRECTION` | `get_transfer_route_paths`; does not establish electrical continuity. |

## Existing partial support versus gaps

- Section identity: `SG_CON_SECTION_B(ID, NAME, PG_ID, GRID_ID)`; `get_section_definition` exposes optional `COMPOSITION_DESCRIPTION, MEMBER_COUNT, FORMULA_STR, FORMULA_CODE, FORMULA_MODE, EFFECT_DATE, DISEFFECT_DATE, SECTION_STATE, LIMITTABLE_ID`. It explicitly does **not** execute formulas, resolve membership or verify limits. Do not invent a native line-limit schema.
- Distribution events exist: `SG_DEV_DBREAKER_H_PSIGNAL_{year}` uses `OCCUR_TIME, DBREAKER_ID, SIGNAL_VAL`; `SG_DEV_DBREAKER_H_SCHANGE_{year}` uses `OCCUR_TIME, ID, STATUS_VALUE`; `SG_DEV_DPWRTRANSFM_H_OUTAGE_{year}` uses `POWER_OFF_ST, ID`, with `POWER_OFF_ET` needed for overlap/duration. Selectors include `FEEDER_ID, DATASOURCE_ID`; optional evidence includes `EVENT_ID, NAME, CHANGE_REASON, FUNCTION_CODE`. Native tools are `query_distribution_events` and `summarize_distribution_outages`. These distribution identities cannot masquerade as transmission generator maintenance.
- No established native adapter was found for generic load/renewable forecast issuance, transmission-generator maintenance schedules, dispatchable capacity events, demand response contracts, or storage efficiency/SOC recurrence. Synthetic companion tables for these gaps can remain explicitly development-only, queried through **the same** `describe_data_table`, `execute_data_query`, `prepare_readonly_sql` / `execute_readonly_sql` tools. Generic SQL access is native tool reuse, not proof of production table compatibility. Do not rename invented tables to plausible `SG_*` names.
- Native transfers support plans and route membership, not the companion's arbitrary plan-versus-actual/loss table. Link actuals through established endpoint series when justified; keep unimplemented reconciliation explicit.

## Bespoke discovery override

`scripts/synthetic_mcp.py:18–35` replaces `gateway.network_models.discover`. This changes the response contract: `formats` becomes a list instead of native format metadata dictionaries; light discovery loses `electrical_views`, source driver/snapshot, time basis, selection rules, cache information, `build_enabled`, `default_purpose`, and `next_actions`. Detailed discovery loses installation status, selection profiles, default format and the native `purposes` shape. Existing `tests/test_network_models.py` expects native discovery; no consumer compatibility guarantee follows from keeping the tool name unchanged.

**Recommendation:** remove the monkeypatch. Keep normal gateway methods/tool schemas and fixture-backed source configuration. Optional synthetic catalog/case resources may provide test metadata without becoming prerequisites for normal business discovery. If dynamic source scopes need first-class discovery, implement a general source-backed extension preserving the native schema for both real and synthetic backends, with consumer contract tests. Synthetic business tests should exercise normal object→metric→source→series discovery rather than relying only on direct SQL against `SYN_*` tables.
