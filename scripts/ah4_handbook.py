"""Render an offline, data-driven SGAI handbook and vector topology."""

from pathlib import Path
from html import escape
import subprocess
from epri_national_dispatch_bus.ah4 import REF, PIN

BRAND = Path("docs/brand/sgai")


def table(header, rows):
    return (
        "<table><thead><tr>"
        + "".join(f"<th>{escape(x)}</th>" for x in header.split("|"))
        + "</tr></thead><tbody>"
        + "".join(
            "<tr>" + "".join(f"<td>{escape(str(x))}</td>" for x in row) + "</tr>"
            for row in rows
        )
        + "</tbody></table>"
    )


def topology(r):
    names = [x + "变电所" for x in ("广德", "敬亭", "河沥", "官山")]
    stations = [
        next(k for k, v in r["stations"].items() if v["name"] == n) for n in names
    ]
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1100" height="410" viewBox="0 0 1100 410"><title>SGAI-AH4 安徽四站 500 kV 等值网架</title><rect width="1100" height="410" rx="20" fill="#082e42"/><g font-family="Arial,Hiragino Sans GB,sans-serif" text-anchor="middle" fill="white">',
        '<text x="550" y="46" font-size="21" letter-spacing="3">SGAI-AH4   /   500 kV   /   2026-12-18   12:38   UTC+8</text>',
    ]
    for i, k in enumerate(stations):
        x = 115 + 290 * i
        if i:
            pair = [
                line
                for line in r["lines"]
                if {line["a"], line["b"]} == {stations[i - 1], k}
            ]
            if len(pair) != 2:
                raise ValueError("double circuit required")
            for j, line in enumerate(pair):
                y = 175 + j * 32
                svg.append(
                    f'<path d="M{x - 290} {y}H{x}" stroke="#37dac1" stroke-width="5"/><text x="{x - 145}" y="{y - 18 if not j else y + 36}" font-size="19">{escape(line["name"])}</text>'
                )
        color = "#ffbb56" if k == r["slack"] else "#ffffff"
        svg.append(
            f'<path d="M{x} 139V255" stroke="{color}" stroke-width="13"/><text x="{x}" y="108" font-size="30" fill="{color}">{names[i][:2]}</text><text x="{x}" y="297" font-size="23">{r["stations"][k]["kv"]:.2f} kV</text>'
        )
    svg.append(
        '<text x="550" y="366" font-size="19" fill="#a3dfdf">双线表示双回线路　·　琥珀色标记电压参考站　·　电压为双母线实测均值</text></g></svg>'
    )
    return "".join(svg)


def handbook(folder, doc):
    (ref,) = [i for i in doc["items"] if i["record"]["time"] == REF]
    r = ref["record"]
    v = ref["review"]
    st = r["stations"]

    def name(k):
        return st[k]["name"][:2]

    for filename in ["SGAI.svg"]:
        (folder / filename).write_bytes((BRAND / filename).read_bytes())
    (folder / "network.svg").write_text(topology(r))
    pages = []

    def page(title, subtitle, body):
        n = len(pages) + 1
        pages.append(
            f'<section><header><img src="SGAI.svg"/> 国调网架算例集 <span>AH4　 /　 V1.0　 /　研究用</span></header><small>{subtitle}</small><h1>{title}</h1>{body}<footer>SGAI-AH4　 /　 安徽四站等值实验 <span>{n:02}　 /　06</span></footer></section>'
        )

    page(
        "SGAI-AH4",
        "安徽四站　 /　 500 kV 交流潮流",
        """<h2>网架算例说明书</h2><img class="map" src="network.svg"/>
    <div class="hero">4 座变电站　 /　 6 条内部线路　 /　 60 个历史分钟</div>
    <p>用同一套网架回放 2026 年 12 月 18 日 12:00 至 12:59 的实测边界，比较线路潮流、站点电压与量测的差异。参考分钟为北京时间 12:38，对应安徽电网 12 月 14 日至 20 日的负荷峰值。</p>
    <aside>适用范围　量测一致性复核、线路参数研究、边界敏感性分析。未核实历史开关初态、外网响应和热稳定限值，不能作为调度操作或安全校核依据。</aside>
    <p>02　快速开始　　 03　网架与参数　　 04　边界与符号　　 05　结果核对　　 06　溯源与复现</p>""",
    )
    page(
        "打开第一个算例",
        "01　 /　 QUICK START",
        f"""<p>解压后在根目录运行以下代码。验证环境为 pandapower {doc["engine"]}。已安装依赖后，模型可在断网环境中直接求解。</p>
    <pre>import pandapower as pp

net = pp.from_json("SGAI-AH4.json")
pp.runpp(net, numba=False, init="flat",
         calculate_voltage_angles=True)
assert net.converged
print(net.bus[["name", "vn_kv"]])
print(net.res_bus[["vm_pu", "va_degree"]])
print(net.res_line[["p_from_mw", "q_from_mvar"]])
print(net.res_ext_grid[["p_mw", "q_mvar"]])</pre>
    <h2>先核对参考结果</h2><p>平衡节点的有功应约为 {v["slack_mw"]:.2f} MW，无功约为 {v["slack_mvar"]:.2f} Mvar。负有功表示平衡节点从模型吸收功率。查看线路结果时，用相同索引关联 net.line 和 net.res_line。</p>
    <h2>选择其他分钟</h2><p>在 index.csv 中按北京时间选择模型文件，替换上方文件名。例如 minutes/SGAI-AH4-1215.json 对应 12:15。每个文件都包含完整网架，求解前无需先加载参考算例。</p>
    <aside>接入已挂载该版本的网关时，调用 get_national_grid_case，grid 使用 SGAI-AH4，history_at 可指定 2026-12-18T12:15:00+08:00。省略时间会打开固定的参考算例。</aside>""",
    )
    page(
        "四站与六条线路",
        "02　 /　 NETWORK",
        table(
            "站点|实测母线一 / kV|实测母线二 / kV|均值 / kV|计算偏差 / kV",
            [
                [
                    name(k),
                    *[f"{x:.3f}" for x in a["bars"].values()],
                    f"{a['kv']:.3f}",
                    f"{v['delta_kv'][k]:+.3f}",
                ]
                for k, a in st.items()
            ],
        )
        + """<p>每站保留一个 500 kV 等值节点。母线读数按设备 ID 顺序列出，未复原站内分段。敬亭双母线电压均值固定为参考，故其偏差为零。</p><h2>正序参数与模型方向</h2>"""
        + table(
            "线路|首端→末端|km|R / Ω|X / Ω|B / μS",
            [
                [
                    x["name"],
                    name(x["a"]) + "→" + name(x["b"]),
                    x["km"],
                    x["R"],
                    x["X"],
                    x["B"],
                ]
                for x in r["lines"]
            ],
        )
        + """<p>每回独立建模。表中是整条线路总值。按实际长度折算每千米电阻、电抗和电容，对称 π 型两端各分配一半电纳。方向只定义符号，与当时输电方向无关。</p><pre>C [nF/km] = 1000 × B [μS] / (2π × 50 × L [km])</pre><aside>50 Hz 和 100 MVA 用作换算基准。热限值未核定，不能用 loading_percent 判断过载。线路两端实测功率只参与结果复核。</aside>""",
    )
    page(
        "实测边界如何进入模型",
        "03　 /　 BOUNDARY",
        """<p>17 个外联线路本侧端口、8 个主变高压绕组、2 个线路高抗共形成 27 条定功率等值记录。以下按站汇总参考分钟输入，保留原始符号。</p>"""
        + table(
            "站点|外联端数|绕组数|高抗数|合计 MW|合计 Mvar",
            [
                [
                    name(k),
                    *[
                        sum(x["table"] == t for x in b)
                        for t in [
                            "SG_DEV_ACLINEEND_B",
                            "SG_DEV_TRANSFMWD_B",
                            "SG_DEV_SHUNTREACTOR_B",
                        ]
                    ],
                    *[f"{sum(x[j] for x in b):+.2f}" for j in ["p", "q"]],
                ]
                for k in st
                for b in [[x for x in r["boundary"] if x["station"] == k]]
            ],
        )
        + """<h2>读懂正负号</h2><p>边界以 net.load 表达。正有功表示从站内流向外部，负有功表示外部向站内注入。高抗取实测无功，模型忽略其有功损耗。变压器低压侧、外部电网以及调压行为均未展开。</p><p>线路两端的正值分别表示从所在母线流入线路。计算首端和末端有功相加可得到模型线路有功损耗。两端实测值的和还受采样不同步等因素影响。</p><h2>为何保留平衡偏差</h2><p>参考节点吸收或补充定功率边界与模型损耗的差额。不能将此项直接归为实际网损、缺失负荷或发电出力。修改输入后须单独记录平衡节点变化。</p><aside>历史时点只取同一来源的同一分钟，未用另一分钟或其他电网替代。分钟对齐不保证所有设备在同一秒采样。</aside>""",
    )
    by_id = {x["id"]: x for x in v["ends"]}
    page(
        "参考分钟的逐端复核",
        "04　 /　 VALIDATION",
        """<p>偏差为计算值减实测值。末列假设测点同时覆盖本端高抗，先将该高抗实测无功加到线路计算值，再与量测比较。两种口径使用同一次潮流求解。</p>"""
        + table(
            "线路|站点|实测 MW|计算 MW|ΔP / MW|ΔQ / Mvar|含高抗 ΔQ",
            [
                [
                    line["name"],
                    name(k),
                    f"{obs[0]:.2f}",
                    *[
                        f"{e[j]:+.2f}"
                        for j in ["p", "delta_p", "delta_q", "delta_q_with_reactor"]
                    ],
                ]
                for line in r["lines"]
                for k, end, obs in zip(
                    [line["a"], line["b"]], line["ends"], line["observed"], strict=True
                )
                for e in [by_id[end]]
            ],
        )
        + """<h2>重点核查山沥、官沥两回线</h2><p>山沥官山端和官沥河沥端的偏差均超过 100 Mvar。计入相应高抗后，两端偏差分别为 +10.43 和 +13.79 Mvar。仍需用接线资料和测点定义确认计量边界。</p><aside>60 个分钟的交流潮流均已收敛。收敛只说明数值求解成功。参考分钟仍有 86.82 MW 的平衡功率，不能据此认定已还原实际运行方式。</aside>""",
    )
    page(
        "追溯与复现实验",
        "05　 /　 PROVENANCE",
        f"""<p>网架归属与对象关系来自 Atlas，设备台账及历史量测来自国调服务总线。使用数据源 {r["source"]}。所有时间均为 UTC+8。每个历史分钟独立保留输入、计算结果和内容标识。</p>"""
        + table(
            "文件或字段|用途",
            [
                ["SGAI-AH4.json", "12:38 参考模型，直接由 pandapower 打开"],
                ["minutes/", "其余 59 个独立模型"],
                ["index.csv", "时间、文件、算例 ID、平衡偏差与最大误差"],
                ["ah4.json / items", "record 为模型输入，review 为逐端对照结果"],
                ["record.evidence", "量测查询任务编号及原始文件 SHA-256"],
                ["boundaries.csv", "60 个分钟的 27 项边界输入及设备标识"],
                ["network.svg", "可缩放网架图，仅显示内部线路"],
                ["SHA256SUMS", "逐文件完整性校验清单"],
            ],
        )
        + f"""<h2>建议复现实验</h2><p>逐分钟读取 index.csv，按绝对值比较平衡功率。选择偏差最大的分钟，逐端检查 P、Q 和高抗口径。需要改变边界时，另存模型并记录基准 case_id、修改量和求解设置，将结果标记为假设场景。</p><p>参考算例 ID</p><code>{ref["case_id"]}</code><p>算例库内容摘要　/　规范化 JSON</p><code>{PIN}</code><aside>SGAI 是项目内研究系列名称。资料包含真实生产数据，仅限授权环境使用。发布或引用时请保留版本、观察时刻和适用范围。</aside>""",
    )
    css = """@page{size:A4;margin:0}*{box-sizing:border-box}body{margin:0;color:#082e42;font:14px/1.7 Arial,"Hiragino Sans GB",sans-serif}section{position:relative;height:296mm;padding:15mm 16mm;break-after:page}section:last-child{break-after:auto}header,footer{font-size:12px;letter-spacing:1px;padding-bottom:12px;border-bottom:1px solid #bdd5d6}header img{width:103px;vertical-align:middle;margin-right:15px}span{float:right;color:#326677}footer{position:absolute;bottom:10mm;left:16mm;right:16mm;border-top:1px solid #bdd5d6;border-bottom:none;padding-top:10px}small{display:block;margin-top:27px;color:#08796d;font:bold 13px Arial,"Hiragino Sans GB";letter-spacing:2px}h1{font-size:33px;line-height:1.3;margin:9px 0 19px}section:first-child h1{font:bold 79px Arial;letter-spacing:-3px;margin:0}h2{font-size:19px;margin:20px 0 8px}section:first-child h2{margin:0 0 18px}.map{width:100%}.hero{font-size:18px;font-weight:bold;margin:22px 0}aside{background:#eaf6f4;border-left:4px solid #098676;padding:14px 18px;margin:20px 0}pre{background:#082e42;color:white;padding:18px;font:14px/1.55 Menlo,monospace}code{font:13px Menlo,monospace}table{border-collapse:collapse;width:100%;font-size:13px}th,td{text-align:right;padding:6px 7px;border-bottom:1px solid #d7e6e6}th{background:#0b4053;color:white}th:first-child,td:first-child,section:last-child td,section:last-child th{text-align:left}tr:nth-child(even){background:#f2f8f8}"""
    css += """@media screen{body{background:#e7eff1}section{width:210mm;margin:16px auto;background:white;box-shadow:0 3px 18px #082e4220}}"""
    html = folder / "guide.html"
    html.write_text(
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>SGAI-AH4 安徽四站网架算例说明书</title><style>'
        + css
        + "</style>"
        + "".join(pages)
        + "</html>"
    )
    subprocess.run(["weasyprint", str(html), str(folder / "SGAI-AH4.pdf")], check=True)
