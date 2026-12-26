"""Make a stand-alone private pandapower archive for each pinned minute."""

import hashlib
from .ah4_handbook import handbook
import csv
import io
import os
import zipfile
import json
from .national_week_capture import OUT
from epri_national_dispatch_bus.ah4 import PIN, REF, build
from epri_national_dispatch_bus.grid_case import digest


def run():
    import pandapower as pp

    os.umask(0o077)
    folder = OUT / "SGAI-AH4"
    doc = json.loads((folder / "ah4.json").read_text())
    if digest(doc) != PIN:
        raise ValueError("Unpinned AH4 build")
    handbook(folder, doc)
    tmp = folder / "SGAI-AH4-v1.tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(folder / "ah4.json", "ah4.json")
        for filename in ("SGAI-AH4.pdf", "guide.html", "SGAI.svg", "network.svg"):
            z.write(folder / filename, filename)
        z.write("docs/brand/sgai/README.md", "brand.md")
        z.writestr(
            "README.md",
            """# SGAI-AH4 / 安徽四站 500 kV 等值网架 · v1

请先阅读 SGAI-AH4.pdf 或在浏览器中打开 guide.html。所有资料仅限授权环境离线使用。
参考模型 SGAI-AH4.json 对应北京时间 2026-12-18 12:38。其余分钟请查 index.csv。
用 pandapower 3.4.0 加载后执行 runpp。研究用途为潮流复核，禁止据此判断运行安全。
boundaries.csv 的设备 ID 请按文本导入，避免电子表格丢失精度。高抗有功按忽略损耗处理。
在解压目录执行 shasum -a 256 -c SHA256SUMS 可以检查文件是否损坏。
""",
        )
        boundary = io.StringIO()
        bw = csv.writer(boundary)
        bw.writerow(
            ["北京时间", "站名", "设备表", "设备ID", "名称", "有功 MW", "无功 Mvar"]
        )
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(
            [
                "北京时间",
                "参考分钟",
                "模型文件",
                "算例ID",
                "平衡MW",
                "平衡Mvar",
                "最大有功偏差MW",
                "最大无功偏差Mvar",
                "计入高抗后最大无功偏差Mvar",
            ]
        )
        for item in doc["items"]:
            r = item["record"]
            a = item["review"]
            for x in r["boundary"]:
                bw.writerow(
                    [
                        r["time"],
                        r["stations"][x["station"]]["name"],
                        x["table"],
                        x["id"],
                        x["name"],
                        x["p"],
                        x["q"],
                    ]
                )
            name = (
                "SGAI-AH4.json"
                if r["time"] == REF
                else "minutes/SGAI-AH4-12" + r["time"][14:16] + ".json"
            )
            raw = pp.to_json(build(r))
            z.writestr(name, raw)
            w.writerow(
                [
                    r["time"],
                    r["time"] == REF,
                    name,
                    item["case_id"],
                    a["slack_mw"],
                    a["slack_mvar"],
                    a["max_p_mw"],
                    a["max_q_mvar"],
                    max(abs(e["delta_q_with_reactor"]) for e in a["ends"]),
                ]
            )
        z.writestr("index.csv", buf.getvalue().encode("utf-8-sig"))
        z.writestr("boundaries.csv", boundary.getvalue().encode("utf-8-sig"))
    with zipfile.ZipFile(tmp, "a", zipfile.ZIP_DEFLATED) as z:
        checks = {f: hashlib.sha256(z.read(f)).hexdigest() for f in z.namelist()}
        z.writestr("SHA256SUMS", "".join(f"{sha}  {f}\n" for f, sha in checks.items()))
    with zipfile.ZipFile(tmp) as z:
        if z.testzip() or len(z.namelist()) != 70:
            raise ValueError("incomplete archive")
    tmp.replace(folder / "SGAI-AH4-v1.zip")


if __name__ == "__main__":
    run()
