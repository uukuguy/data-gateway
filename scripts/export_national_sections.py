"""Export authorized Atlas candidates to a local, private ZIP without modifying the gateway."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED

from data_gateway.client import connect
from epri_national_dispatch_bus.exports import csv_page
from epri_national_dispatch_bus.section_atlas import candidate_digest, root_groups

FIELDS = ('section_id', 'name', 'section_root', 'root_name', 'grid_id', 'attachment',
          'grid_relation', 'endpoint_roots', 'modes', 'cross_grid_pairs', 'cross_device_count',
          'running_state', 'declared_members', 'member_rows', 'member_count_status',
          'unclassified_rows', 'endpoint_issues', 'manager_status', 'operating_area_verified',
          'scope')
PAGE_SIZE = 50


async def collect(session):
    rows, ids = [], set()
    baseline = None
    for page in range(1, 10001):
        response = await session.call_tool('discover_national_bus', dict(
            business_goal='省间断面', object_type='断面', choice_page=page, choice_page_size=PAGE_SIZE))
        packet = response.structuredContent
        if not packet or packet['status'] != 'ok' or packet.get('gaps'):
            raise ValueError('Section discovery unavailable or incomplete')
        summary = packet['data']['section_summary']
        current = {k: v for k, v in summary.items()
                   if k not in ('candidates', 'choice_page', 'choice_page_size', 'next_choice_page')}
        if not current['model_generations'] or current['operating_area_verified'] is not False or current['complete_inventory'] is not False:
            raise ValueError('Missing generations or unexpected territory scope')
        if baseline is None:
            baseline = current
        if current != baseline:
            raise ValueError('Atlas changed during export. Restart from page one.')
        total = current['total_candidates']
        expected = min(PAGE_SIZE, total - len(rows))
        batch = summary['candidates']
        if (summary['choice_page'] != page or summary['choice_page_size'] != PAGE_SIZE
                or len(batch) != expected or expected <= 0):
            raise ValueError('Invalid or incomplete page')
        for row in batch:
            key = row['section_id']
            if not key or key in ids or row['operating_area_verified'] is not False:
                raise ValueError('Duplicate, missing identity or unsupported scope')
            ids.add(key)
            rows.append(row)
        more = len(rows) < total
        if summary['next_choice_page'] != (page + 1 if more else None):
            raise ValueError('Invalid continuation')
        if not more:
            if (candidate_digest(rows) != baseline['candidates_sha256']
                    or root_groups(rows, baseline['top_grids']) != baseline['root_groups']):
                raise ValueError('Candidate contents or root counts differ from the gateway')
            return baseline, rows
    raise ValueError('Page budget exhausted')


def write_export(path, summary, rows):
    names = summary['top_grids']
    def enrich(row):
        root = row['section_root']
        return dict(row, root_name=names.get(root),
                    attachment='unresolved' if not root else 'direct' if row['grid_id'] == root else 'descendant',
                    scope='跨省设备关联候选，经营区及在运状态未核实')
    payload = b'\xef\xbb\xbf' + csv_page(map(enrich, rows), FIELDS, numeric_fields=())
    manifest = dict(summary, csv_sha256=hashlib.sha256(payload).hexdigest(),
                    import_note='按 UTF-8 导入，编码列使用文本格式防止长整数丢失精度。公式前缀已转义。')
    # Link only a finished file, without overwriting an existing delivery.
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        with ZipFile(tmp, 'w', compression=ZIP_DEFLATED) as archive:
            archive.writestr('section-candidates.csv', payload)
            archive.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=2))
        tmp.flush()
        os.fsync(tmp.fileno())
        os.link(tmp.name, path)


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--connection', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    cfg = json.loads(args.connection.read_text())
    scheme, token = cfg['headers']['Authorization'].split(' ', 1)
    if scheme != 'Bearer' or not token:
        raise ValueError('Expected bearer authentication')
    os.environ['DATA_GATEWAY_TOKEN'] = token
    async with connect(None, cfg['url']) as session:
        summary, rows = await collect(session)
    write_export(args.output, summary, rows)
    print(json.dumps(dict(candidates=len(rows), roots=len(summary['root_groups']),
                          operating_area_verified=False)))


if __name__ == '__main__':
    asyncio.run(main())
