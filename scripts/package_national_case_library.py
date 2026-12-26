"""Verify and assemble a portable local study library without access to a live bus."""
import argparse
from collections import Counter
from html import escape
import json
import os
from pathlib import Path
import zipfile

from scripts.build_national_case_library import LEVELS, verify_files, write_json, sha
from epri_national_dispatch_bus.private_replay import database


def index_html(cases):
    rows = []
    for item in cases:
        links = []
        for engine, label in (("pandapower", "pandapower"), ("pypsa", "PyPSA")):
            entry = item["engines"][engine]
            href = item["grid_id"] + "/"
            links.append(f'<td><a href="{href}{entry["native"]["filename"]}" download>{label}</a>'
                         f' · <a href="{href}{engine}.zip" download>完整包</a></td>')
        rows.append(f'<tr><td>{escape(item["level"])}</td><td>{escape(item["name"])}</td>'
                    f'<td>{item["grid_id"]}</td><td>{item["buses"]:,}</td><td>{item["lines"]:,}</td>'
                    f'<td>{item["islands"]}</td>{"".join(links)}</tr>')
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>国调电网研究算例库 · 01</title>
<style>body{font:16px/1.6 system-ui;color:#143044;background:#f5f8fa;max-width:1120px;margin:4% auto;padding:0 20px}
h1{margin:8px 0}header,a{color:#056c70}header{font-weight:bold}p{max-width:880px}div{overflow:auto}
table{width:100%;border-collapse:collapse;background:white;font-size:14px;white-space:nowrap}
td,th{padding:9px 12px;border-bottom:1px solid #dce6ed;text-align:right;font-variant-numeric:tabular-nums}
th{background:#15374b;color:white}td:nth-child(-n+2),th:nth-child(-n+2){text-align:left}
tr:hover{background:#e6f4f4}a{text-underline-offset:3px}</style>
<header>国调总线　/　ATLAS　/　第一批</header><h1>电网研究算例库</h1>
<p>36 个电网 · 220 kV 及以上内部交流线路 · 包含下级电网 · 两种引擎均通过交流潮流和线性优化</p>
<p><b>仅限研究。</b>厂站按电压层合并。采用演示阻抗、容量、小负荷及逐岛平衡源，未接入真实运行断面和跨层主变。各电网范围可能重叠，数量不宜累加。</p>
<p>引擎链接下载原生模型。完整包另含假设、质量报告与元件映射。
<a href="catalog.json">机器可读目录</a> · <a href="SHA256SUMS">文件校验</a></p>
<div><table><thead><tr><th>层级</th><th>电网</th><th>原码</th><th>母线</th><th>线路</th><th>电气岛</th>
<th>JSON</th><th>NetCDF</th></tr></thead><tbody>""" + "\n".join(rows) + "</tbody></table></div></html>"


def package(root, atlas):
    catalog = json.loads((root / "catalog.json").read_text())
    cases = catalog["cases"]
    if Counter(c["level"] for c in cases) != LEVELS or len({c["grid_id"] for c in cases}) != len(cases):
        raise ValueError("Incomplete first batch")
    files = ["catalog.json", "index.html"]
    with database(atlas) as db:
        fingerprint = db.execute("SELECT digest FROM manifest").fetchone()[0]
    for c in cases:
        grid = c["grid_id"]
        if not grid.isdigit() or c["status"] != "passed":
            raise ValueError("Unverified case")
        folder = root / grid
        files.append(f"{grid}/case.json")
        for engine in ("pandapower", "pypsa"):
            receipt = json.loads((folder / (engine + ".json")).read_text())
            if (not receipt["passed"] or receipt["model_revision"] != c["model_revision"]
                    or receipt["case_id"] != c["case_id"] or receipt["engine"] != engine
                    or any(receipt[k] != c["engines"][engine][k] for k in ("native", "bundle", "validation"))):
                raise ValueError("Receipt mismatch")
            verify_files(folder, receipt)
            with zipfile.ZipFile(folder / receipt["bundle"]["filename"]) as archive:
                model = json.loads(archive.read("source-model.json"))
                if model["source_instance"] != fingerprint:
                    raise ValueError("Atlas mismatch")
            files.extend(f"{grid}/{v}" for v in (engine + ".json", receipt["native"]["filename"],
                                                   receipt["bundle"]["filename"]))
    catalog["source_fingerprint"] = fingerprint
    write_json(root / "catalog.json", catalog)
    (root / "index.html").write_text(index_html(cases))
    (root / "SHA256SUMS").write_text("".join(f"{sha(root / f)}  {f}\n" for f in files))
    target = root.with_name(root.name + ".zip")
    temp = target.with_suffix(".zip.tmp")
    with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=2) as z:
        for f in files + ["SHA256SUMS"]:
            z.write(root / f, f)
    with zipfile.ZipFile(temp) as z:
        if z.testzip() or len(z.namelist()) != len(files) + 1:
            raise ValueError("Archive verification failed")
    temp.replace(target)
    print(target, sha(target))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--atlas", type=Path, default=Path("runtime/atlas-replay"))
    parser.add_argument("--output", type=Path, default=Path("runtime/national-grid-cases/batch-1"))
    args = parser.parse_args()
    os.umask(0o077)
    package(args.output.resolve(), args.atlas.resolve())
