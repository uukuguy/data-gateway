"""Compare the task renderer's metric slots with an independently supplied display contract."""

from html import escape
import re

from scripts.capstone_field_errors import read_receipt


def valid_display(spec):
    return (
        set(spec) == {"id", "label", "unit", "decimals"}
        and isinstance(spec["id"], str)
        and re.fullmatch("[a-z][a-z0-9_]{0,39}", spec["id"])
        and isinstance(spec["label"], str)
        and isinstance(spec["unit"], str)
        and type(spec["decimals"]) is int
        and 0 <= spec["decimals"] <= 6
    )


def display_value(task, metric):
    """Resolve adjacent placeholders for layout matching, without certifying their values."""
    link = metric["ref"]
    item = task.evidence[link["evidence_id"]]
    value = item["result"]
    partial = item.get("query_truncated", False)
    if not link["pointer"].startswith("/"):
        raise ValueError
    for part in link["pointer"][1:].split("/"):
        if isinstance(value, dict) and "status" in value:
            partial = item.get("query_truncated", False) or value["status"] == "partial"
        part = part.replace("~1", "/").replace("~0", "~")
        value = value[int(part)] if isinstance(value, list) else value[part]
    if type(value) is not int:
        value = float(value)
    return format_value(value, metric) + ("（部分数据）" if partial else "")


def format_value(value, spec):
    return f"{value:,.{spec['decimals']}f}" + (
        " " + spec["unit"] if spec["unit"] else ""
    )


def verify_display(root, task, metric_id, value, reference):
    spec = read_receipt(reference)
    if not valid_display(spec) or spec["id"] != metric_id:
        return "invalid_display_reference"
    doc = task.document
    metrics = {m["id"]: m for m in doc["metrics"]}
    if len(metrics) != len(doc["metrics"]):
        return "display_definition_mismatch"
    values = {}
    for key, metric in metrics.items():
        definition = {k: v for k, v in metric.items() if k != "ref"}
        if not valid_display(definition):
            return "display_definition_mismatch"
        if key == metric_id:
            if spec != definition:
                return "display_definition_mismatch"
            values[key] = format_value(value, spec)
        else:
            values[key] = display_value(task, metric)

    slots = set()

    def expand(text):
        def replace(match):
            slots.add(match[1])
            return values[match[1]]

        return re.sub(r"\{\{([a-z][a-z0-9_]*)\}\}", replace, text)

    summary = expand(doc["summary"])
    sections = [(s["heading"], expand(s["body"])) for s in doc["sections"]]
    filename = {"html": "report.html", "markdown": "report.md"}[task.format]
    if task.artifact != filename or task.delivery["file"] != filename:
        return "display_artifact_mismatch"
    report = (root / filename).read_text(encoding="utf-8")
    if task.format == "markdown":
        if metric_id not in slots:
            return "metric_not_displayed"
        header = "# " + doc["title"] + "\n\n> "
        body = summary + "\n\n" + "".join(f"## {h}\n\n{t}\n\n" for h, t in sections)
        _, separator, content = report[len(header) :].partition("\n\n")
        if (
            not report.startswith(header)
            or not separator
            or not content.startswith(body + "## ")
        ):
            return "display_artifact_mismatch"
    else:
        cards = "".join(
            '<div class="card"><div class="label">'
            + escape(m["label"])
            + '</div><div class="number">'
            + escape(values[key])
            + "</div></div>"
            for key, m in metrics.items()
        )
        panels = "".join(
            '<section class="panel"><h2>'
            + escape(h)
            + '</h2><p style="white-space:pre-wrap">'
            + escape(t)
            + "</p></section>"
            for h, t in sections
        )
        # Inline spacing varies with the report theme.
        parts = re.split(r'<section class="summary"(?: style="[^"]*")?>', report)
        expected = (
            escape(summary)
            + '</section><div class="cards">'
            + cards
            + "</div>"
            + panels
        )
        if (
            len(parts) != 2
            or not parts[1].startswith(expected)
            or report.count('<div class="card">') != len(metrics)
        ):
            return "display_artifact_mismatch"
    return None
