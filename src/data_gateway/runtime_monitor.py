"""Process counters and already-open local job stores only."""

import os
import subprocess
import time
from pathlib import Path
from uuid import uuid4
from .diagnostics import identifier
from .monitor_store import number

START = uuid4().hex


def rss():
    try:
        if Path("/proc/self/statm").is_file():
            return int(Path("/proc/self/statm").read_text().split()[1]) * os.sysconf(
                "SC_PAGE_SIZE"
            )
        return (
            int(
                subprocess.check_output(
                    ["/bin/ps", "-o", "rss=", "-p", str(os.getpid())], timeout=0.25
                )
            )
            * 1024
        )
    except (ValueError, OSError, IndexError, subprocess.SubprocessError):
        return None


def safe_job(job, provider):
    row = {k: identifier(job.get(k)) for k in ("job_id", "state", "type")}
    row.update(
        {
            k: number(job.get(k))
            for k in (
                "page_size",
                "stored_rows",
                "completed_shards",
                "reported_count",
                "source_calls",
                "max_source_calls",
                "elapsed_source_seconds",
                "max_total_source_seconds",
            )
        }
    )
    row["provider"] = identifier(provider)
    row["cost_warning"] = bool(
        row["page_size"]
        and row["page_size"] < 200
        and ((row["source_calls"] or 0) >= 20 or job.get("replan_required") == 1)
    )
    return row


def snapshot(mcp, gateway, instance):
    resources = dict(getattr(gateway, "_resources", {}))
    if hasattr(mcp, "series_store"):
        resources["gateway-series"] = mcp.series_store
    jobs = []
    unknown = []
    for name, resource in resources.items():
        read = getattr(resource, "monitor_state", None)
        if not callable(read):
            unknown.append(identifier(name))
            continue
        try:
            jobs.extend(safe_job(row, name) for row in read()[:50])
        except Exception:
            unknown.append(identifier(name))
    return dict(
        instance_id=instance,
        process=f"{os.getpid()}-{START}",
        cpu_seconds=time.process_time(),
        rss_bytes=rss(),
        active=mcp.diagnostics.active,
        write_failures=mcp.diagnostics.write_failures,
        jobs=jobs[:100],
        unknown=unknown[:100],
        running_jobs=(
            sum(j["state"] in ("running", "queued") for j in jobs) if jobs else None
        ),
    )
