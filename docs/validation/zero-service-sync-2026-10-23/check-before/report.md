# 数据服务事实扫描

扫描时间：2026-10-23T08:27:55.240064+00:00；状态：failed。

提供者方法数：52；MCP方法数：0；对齐：False。

## 同步动作

```json
{
  "enabled": false,
  "status": "check_only"
}
```

## 方法差异

```json
{
  "aligned": false,
  "provider_methods": 52,
  "mcp_methods": 0,
  "missing_in_mcp": [
    "dcloud.bigdata.measure.CalculateConMeasHis.ConnectionLineCalConMeas",
    "dcloud.bigdata.measure.CalculateConMeasHis.ConversubstationCalConMeas",
    "dcloud.bigdata.measure.CalculateConMeasHis.ConverterCalConMeas",
    "dcloud.bigdata.measure.CalculateConMeasHis.EsunitCalConMeas",
    "dcloud.bigdata.measure.CalculateConMeasHis.GenericCalConMeas",
    "dcloud.bigdata.measure.CalculateConMeasHis.HvdcsysCalConMeas",
    "dcloud.bigdata.measure.CalculateConMeasHis.PlantCalConMeas",
    "dcloud.bigdata.measure.CalculateConMeasHis.PwrgridCalConMeas",
    "dcloud.bigdata.measure.CalculateConMeasHis.SectionCalConMeas",
    "dcloud.bigdata.measure.CalculateConMeasHis.SubstationCalConMeas",
    "dcloud.bigdata.measure.CalculateDevMeasHis.AclineCalDevMeasure",
    "dcloud.bigdata.measure.CalculateDevMeasHis.BreakerCalDevMeasure",
    "dcloud.bigdata.measure.CalculateDevMeasHis.BusbarCalDevMeasure",
    "dcloud.bigdata.measure.CalculateDevMeasHis.DclineCalDevMeasure",
    "dcloud.bigdata.measure.CalculateDevMeasHis.DisconnectCalDevMeasure",
    "dcloud.bigdata.measure.CalculateDevMeasHis.GeneratorCalDevMeasure",
    "dcloud.bigdata.measure.CalculateDevMeasHis.GroundDisCalDevMeasure",
    "dcloud.bigdata.measure.CalculateDevMeasHis.SeriesCapacitorCalDevMeasure",
    "dcloud.bigdata.measure.CalculateDevMeasHis.SeriesReactorCalDevMeasure",
    "dcloud.bigdata.measure.CalculateDevMeasHis.ShuntCapacitorCalDevMeasure",
    "dcloud.bigdata.measure.CalculateDevMeasHis.ShuntReactorCalDevMeasure",
    "dcloud.bigdata.measure.CalculateDevMeasHis.SvcCalDevMeasure",
    "dcloud.bigdata.measure.CalculateDevMeasHis.SvgCalDevMeasure",
    "dcloud.bigdata.measure.CalculateDevMeasHis.TransformerWindCalDevMeasure",
    "dcloud.bigdata.measure.ConMeasureHis.ConnectionLineConMeasure",
    "dcloud.bigdata.measure.ConMeasureHis.ConversubstationConMeasure",
    "dcloud.bigdata.measure.ConMeasureHis.ConverterConMeasure",
    "dcloud.bigdata.measure.ConMeasureHis.EsunitConMeasure",
    "dcloud.bigdata.measure.ConMeasureHis.GenericConMeasure",
    "dcloud.bigdata.measure.ConMeasureHis.HvdcsysConMeasure",
    "dcloud.bigdata.measure.ConMeasureHis.IndustryConMeasure",
    "dcloud.bigdata.measure.ConMeasureHis.PlantConMeasure",
    "dcloud.bigdata.measure.ConMeasureHis.PwrgridConMeasure",
    "dcloud.bigdata.measure.ConMeasureHis.SectionConMeasure",
    "dcloud.bigdata.measure.ConMeasureHis.SubstationConMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.AclineDevMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.BreakerDevMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.BusbarDevMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.DclineDevMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.DisconnectDevMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.GeneratorDevMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.GroundDisDevMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.PwrgridFMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.PwrgridMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.SeriesCapacitorDevMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.SeriesReactorDevMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.ShuntCapacitorDevMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.ShuntReactorDevMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.SvcDevMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.SvgDevMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.SyncCondenserDevMeasure",
    "dcloud.bigdata.measure.DevMeasureHis.TransformerWindDevMeasure"
  ],
  "extra_in_mcp": [],
  "contract_gaps": [],
  "business_data_verified": false
}
```

## 元数据对齐

```json
null
```

## 样本调用

| 样本 | 返回状态 | 源访问 | 返回记录 |
|---|---|---|---|

## 局限与错误

服务方法对齐、元数据目录覆盖与样本数据可得性为独立事实；一次扫描不证明所有键或时段有数据。

元数据表及字段见facts.json的metadata，未接入表不推断为源平台无数据。样本记录不等于有效业务指标数。
- ValueError: MCP source capability discovery failed

原始MCP请求/回应：mcp-trace.jsonl；完整独立源观察、schema、差异与样本：facts.json。
